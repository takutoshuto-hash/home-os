"""仮想の家（よくある家族）。5分きざみで日をまたいで動く。

分野: エネルギー（発電・蓄電池・時間帯別料金）／夕食と買い物（冷蔵庫の在庫）／洗濯／家族の帰宅。
家族の行動は「今までどおり」（統計どおりの決まった暮らし方）。Home OS の提案は、
DayPlan や持ち越しの設定（蓄電池の夜の充電など）を変えることで家に入る。

家は World（本当のこと）を読んで動く。エンジンの中の試し走りでは、World の代わりに
「見えていることから作ったありえる未来」を渡す（engine.py）。家の作りは同じ。
"""
from __future__ import annotations

import math
import random

from .recipes import BY_ID
from .world import hm, latest_forecast, said, solar_kw, clear_kw, FC_TIMES, DAY_AHEAD, TWO_AHEAD

CATS = ("veg", "meat", "other")


class Lot:
    """冷蔵庫の中の食材のかたまり。label＝表示の期限（見える）、true＝本当に食べられる最後の日（見えない）。"""
    __slots__ = ("id", "cat", "g", "ppg", "label", "true", "frozen", "seen")

    def __init__(self, id, cat, g, ppg, label, true, frozen=False, seen=False):
        self.id, self.cat, self.g, self.ppg = id, cat, g, ppg
        self.label, self.true, self.frozen, self.seen = label, true, frozen, seen

    def copy(self):
        return Lot(self.id, self.cat, self.g, self.ppg, self.label, self.true, self.frozen, self.seen)


class DayPlan:
    """その日の段取り。朝に「今までどおり」で作り、提案で書き換える。"""
    __slots__ = ("wash", "wash_start", "method", "kid_take_in", "take_in_at", "take_in_then",
                 "wife_early", "dinner", "portions", "shop", "shop_by", "netsuper", "dish_night",
                 "priority", "leftover_lunch", "husband_shop_at", "husband_list", "husband_early", "late_cook",
                 "guests", "extra_shop", "dog_pre", "wet_then", "recipe", "recipe_buy")

    def __init__(self):
        self.wash = True
        self.wash_start = 390
        self.method = None            # None なら朝の予報で決める（今までどおりの決まり）
        self.kid_take_in = None       # 上の子に「帰ったら取り込んで部屋干し」を頼んだ時刻
        self.take_in_at = None        # 大人がこの時刻に取り込む（休みの日）
        self.take_in_then = "dryer"   # 取り込んだあと乾いていなければ: dryer / indoor
        self.wife_early = None        # 妻が早く帰る時刻
        self.dinner = "handmade"      # handmade / quick / out / stock（在庫で作る）
        self.portions = 4
        self.shop = None              # 買い物に行く時刻
        self.shop_by = "wife"
        self.netsuper = None          # ネットスーパーが届く時刻
        self.dish_night = False       # 食洗機を23時に回す
        self.priority = []            # 先に使う食材（lot id）
        self.leftover_lunch = False   # 残りを明日の弁当にする
        self.husband_shop_at = None
        self.husband_list = False     # Home OS の買い物リストをパパに送る（冷蔵庫の中が分かる）
        self.husband_early = None     # パパが早く帰る時刻
        self.late_cook = False        # 19:30 を過ぎても手作りする
        self.guests = 0               # 夕食に来るお客さん（老夫婦の子や孫）
        self.extra_shop = None        # 追加の買い物に行く時刻（来客の買い足し）
        self.dog_pre = None           # 犬の部屋を先に冷やす（暖める）時間帯（分, 分）。室温は安全な範囲のまま
        self.wet_then = None          # 雨で濡れていたとき: rewash（洗い直して乾燥機）/ dryer（乾燥機だけ）。None なら洗い直す
        self.recipe = None            # 勧めたレシピの id（dinner="recipe" のとき。独身）
        self.recipe_buy = None        # そのために帰りに買い足す種類（veg / meat / other）

    def copy(self):
        p = DayPlan()
        for k in self.__slots__:
            v = getattr(self, k)
            setattr(p, k, list(v) if isinstance(v, list) else v)
        return p


def new_metrics():
    return {"solar_kwh": 0.0, "load_kwh": 0.0, "buy_kwh": 0.0, "sell_kwh": 0.0, "buy_evening_kwh": 0.0,
            "grid_charge_kwh": 0.0, "elec_yen": 0.0, "food_yen": 0.0, "grocery_yen": 0.0, "quick_yen": 0.0,
            "out_yen": 0.0, "extra_yen": 0.0, "chore_min": 0.0, "shopping_min": 0.0,
            "loss_direct_g": 0.0, "loss_leftover_g": 0.0, "loss_plate_g": 0.0, "pref_yen": 0.0,
            "wet": 0, "dryer_used": 0, "indoor": 0, "outdoor_dry": 0, "shortage_g": 0.0,
            "dinner": "", "quick_dinners": 0, "handmade_dinners": 0,
            "recipe_dinners": 0, "cook_bonus_yen": 0.0, **{k: 0.0 for k in REC_COLS}, "shop_log": ""}


# 1日ごとの記録の欄（12/22 足した。数えるだけで、家の動きには使わない）。人の時間の内訳は min_、機械が動いた分は mach_（人の時間には入らない）
REC_COLS = ("min_cook", "min_cleanup", "min_laundry", "min_tidy", "min_other", "shop_trips", "conbini_trips",
            "mach_wash_min", "mach_dryer_min", "mach_dish_min", "mach_fan_min", "mach_cook_min",
            "delivery_yen", "topup_yen", "elec_buy_yen", "elec_sell_yen", "elec_basic_yen", "loss_yen")
CHORE_COL = {"breakfast": "min_cook", "lunch": "min_cook", "sick_lunch": "min_cook", "bento": "min_cook", "dinner": "min_cook",
             "wash_setup": "min_laundry", "hang": "min_laundry", "wet": "min_laundry", "fold": "min_laundry", "tidy": "min_tidy"}


class House:
    wet_choice = False       # True なら、濡れた洗濯物を見つけたときに「洗い直す／乾燥機だけ」を選べる（year.run(wet=True)）
    cook_choice = False      # True なら、独身の平日の夕食で簡単なレシピを勧める（cfg.cook があるときだけ）
    cook_n, cook_week, cook_recent = 0, 0, ()      # 作った回数（上達）、今週の自炊の回数、最近作ったレシピ
    room = None              # 犬のいる家だけ: [いまの室温, いつもどおりに動かした場合の室温]
    track = False            # True なら、夕方からの時間の使い方（だれが・何時に・何を）を1日ごとに作る（evening.py）
    clog, defer, carry = (), {}, 0      # 今日出た家事／後に回す家事 {"cleanup"|"fold"|"tidy": "night"|"tomorrow"}／前の日から回ってきた分
    rain_min = {}            # 今日、雨の中を買い物に出た人と、のびた分
    shop_skip = frozenset()  # 買い物に行かないと決めた先の日（前の日のうちに行った）
    ahead = {}               # 先の日の段取り {日: 行動の名前（propose.py）}。その日の朝のはじめに入れる
    fc_note = {}             # 最後に見た予報 {日: {"rain", "p"}}。新しい予報と比べる
    shop_add = frozenset()   # 買い物を延ばした先の日（その日に買い物へ行く）
    week_used = None         # 今週（月曜から）もう使った分 {"food", "late", "extra"}。track=True のとき、家が自分で数える（propose.py が読む）
    appl_next = ()           # 日をまたいだ家電（乾燥機・食洗機・扇風機）の、次の日の分
    auto_wet = False         # エンジンの試し走り: 濡れていたら、その時点で安いほうを選ぶとみなす

    def __init__(self, cfg, world, mode: str = "baseline", dt: int = 5, noise: bool = True,
                 record: bool = False):
        self.cfg, self.world, self.mode, self.dt = cfg, world, mode, dt
        self.noise, self.record = noise, record
        self.d, self.m = 0, 0
        e = cfg.energy
        self.cap = e.battery_kwh
        self.soc = e.battery_start
        self.eta = e.roundtrip ** 0.5
        self.inv: list[Lot] = []
        self.lot_seq = 0
        self.plan = DayPlan()
        self.night_charge = {}       # 日 → その日の23時から翌7時までに、蓄電池をここまで充電（kWh）
        self.hold_days = set()       # 昼（7〜17時）は蓄電池を使わず夕方に回す日
        self.no_night_days = set()   # その日の23時〜翌7時は蓄電池を使わない（明日の夕方に回す）
        self.stock_aware_until = -1      # この日までの買い物は在庫をきちんと見る（提案で入る）
        self.carry_leftover_lunch = False   # 明日の朝、残りを弁当にする（提案で入る）
        self.dinner_override = {}    # 日 → (夕食の形, 遅くても作るか)（提案で入る）
        self.appl = []               # (開始, 終わり, kW)。その日の分
        self.done = set()
        self.obs = []                # このステップで出た「見えていること」（場面の見張り役が読む）
        self.events = []             # Fabric に流すイベント（record=True のとき）
        self.day_rows = []
        self.met = new_metrics()
        self.tot = new_metrics()     # 作ってからの合計（エンジンの試し走りで使う）
        self._month_mean = sum(e.load_month_kwh) / 12
        self.started = False
        self._reset_laundry()
        self._init_fridge()
        if cfg.get("cook"):
            self.cook_n = cfg.cook.start_n
        if cfg.get("dog"):
            self.room = [21.5, 21.5]

    # ------------------------------------------------------------ 作り
    @property
    def persons(self):
        return self.cfg.ideal.persons

    @property
    def has_dryer(self):
        return self.cfg.get("has_dryer", True)

    def _init_fridge(self):
        """最初の冷蔵庫（2日分くらい）。"""
        f = self.cfg.food
        init = f.get("init_fridge") or {"veg": 1000, "meat": 600, "other": 900}
        for cat, g in init.items():
            self._add_lot(cat, g, f.yen_per_g[cat], self.d + f.shelf_days[cat] - 1)

    def _add_lot(self, cat, g, ppg, label, true=None):
        self.lot_seq += 1
        lot = Lot(self.lot_seq, cat, g, ppg, label, label if true is None else true)
        self.inv.append(lot)
        return lot

    def _reset_laundry(self):
        self.ls = "none"
        self.l_end = 0
        self.l_prog = 0.0
        self.l_exp = 0
        self.l_wet = False
        self.l_folded = False
        self.dry_at = None            # 乾いた時刻
        self.fold_late = 0            # 21時までに乾かず、たたむのを次の日へ回した分

    def clone(self, world, dt=None, noise=False) -> "House":
        """エンジンの試し走り用の写し。World を差し替え、合計を0から数え直す。"""
        h = House.__new__(House)
        h.cfg, h.world, h.mode = self.cfg, world, self.mode
        h.dt = dt or self.dt
        h.noise, h.record = noise, False
        h.d, h.m = self.d, self.m
        h.cap, h.soc, h.eta = self.cap, self.soc, self.eta
        h.inv = [l.copy() for l in self.inv]
        h.lot_seq = self.lot_seq
        h.plan = self.plan.copy()
        h.night_charge = dict(self.night_charge)
        h.hold_days = set(self.hold_days)
        h.no_night_days = set(self.no_night_days)
        h.stock_aware_until = self.stock_aware_until
        h.carry_leftover_lunch = self.carry_leftover_lunch
        h.dinner_override = dict(self.dinner_override)
        h.appl = list(self.appl)
        h.done = set(self.done)
        h.obs, h.events, h.day_rows = [], [], []
        h.met = dict(self.met)
        # 写した時点までの今日の分は数えない（合計は写した時点から）
        h.tot = {k: (-v if isinstance(v, (int, float)) else v) for k, v in self.met.items()}
        h._month_mean = self._month_mean
        h.started = self.started
        for k in ("ls", "l_end", "l_prog", "l_exp", "l_wet", "l_folded", "dry_at", "fold_late", "appl_next", "rain_min"):
            setattr(h, k, getattr(self, k))
        h.shop_add, h.shop_skip, h.ahead = set(self.shop_add), set(self.shop_skip), dict(self.ahead)
        if self.week_used:
            h.week_used = dict(self.week_used)
        h.wet_choice, h.auto_wet = self.wet_choice, True
        h.room = list(self.room) if self.room else None
        if self.track:
            h.track, h.clog, h.defer, h.carry = True, list(self.clog), dict(self.defer), self.carry
        h.cook_choice, h.cook_n, h.cook_week, h.cook_recent = self.cook_choice, self.cook_n, self.cook_week, self.cook_recent
        h.rng = random.Random(12345)
        h.wd = world.day(self.d)
        h._presence()
        return h

    def _shop_min(self, who):
        """買い物の時間。雨のときに出た分は長い [推測]。出るまでは分からないので、出た時点（_shop）で rain_min に入れる。"""
        return self.cfg.shopping_min[who] + self.rain_min.get(who, 0)

    # ------------------------------------------------------------ 在宅
    def _presence(self):
        """その日の不在の時間帯を、本当の予定（または試し走りの未来）と段取りから作る。"""
        wd, p = self.wd, self.plan
        self.away = {"husband": [], "wife": [], "kids": [], "sick": []}
        self.carer = None
        people = self.cfg.people
        if wd.workday:
            if "husband" in people:
                carry = p.shop_by == "husband" and p.husband_shop_at is not None
                hb = wd.husband_return + (20 + self.rain_min.get("husband", 0) if carry else 0)
                if p.husband_early is not None:
                    hb = min(hb, p.husband_early)
                self.away["husband"] = [(people.husband.leave, hb)]
            wb = wd.wife_return + (self._shop_min("wife") if p.shop is not None and p.shop_by == "wife" else 0)
            if p.wife_early is not None:
                wb = min(wb, p.wife_early)
            self.away["wife"] = [(people.wife.leave, wb)] if not people.wife.get("home") else (
                [(p.shop, p.shop + self._shop_min("wife"))] if p.shop is not None and p.shop_by == "wife" else [])
            if "kids" in people:
                self.away["kids"] = [(people.kids.leave, people.kids["return"])]
            self.away["sick"] = list(self.away["kids"])
            fv = wd.fever
            if fv:
                self.carer = fv["carer"]
                if fv["first"]:
                    back = fv["call"] + 30
                    self.away["sick"] = [(self.away["kids"][0][0], back)]
                    if self.away[self.carer]:
                        s, e = self.away[self.carer][0]
                        self.away[self.carer] = [(s, min(e, back))]
                else:
                    self.away["sick"] = []
                    self.away[self.carer] = []
        else:
            if p.shop is not None and p.shop_by == "wife":
                self.away["wife"] = [(p.shop, p.shop + self._shop_min("wife") + 15)]
            if p.dinner == "out":
                for k in self.away:
                    self.away[k] = self.away[k] + [(1080, 1200)]
        for who in ("husband", "wife", "kids"):        # いない人（独身の夫・子、老夫婦の子）は、いつも家にいない
            if who not in people:
                self.away[who] = [(0, 1441)]
                if who == "kids":
                    self.away["sick"] = [(0, 1441)]

    def home(self, who, m):
        for s, e in self.away[who]:
            if s <= m < e:
                return False
        return True

    def adult_home(self, m):
        return self.home("husband", m) or self.home("wife", m) or "grand" in self.cfg.people     # 祖父母は家にいる（family_mix）

    def anyone_home(self, m):
        return self.adult_home(m) or self.home("kids", m) or self.home("sick", m)

    def next_adult_return(self, m):
        """m 以降で、最初に大人が家にいる時刻。"""
        t = m
        while t < 1440:
            if self.adult_home(t):
                return t
            t += 5
        return 1440

    # ------------------------------------------------------------ 1日の始まり
    def _start_day(self):
        cfg = self.cfg
        self.wd = wd = self.world.day(self.d)
        self.rng = random.Random((wd.seed ^ 0xA5A5) if self.noise else 12345)
        self.met = new_metrics()
        self.appl, self.rain_min = [], {}
        self.done = set()
        if self.track:
            self.clog, self.defer = [], {}
        if wd.weekday == 0 or not self.week_used:
            self.week_used = {"food": 0.0, "late": 0, "extra": 0.0, "easy": 0}
        self._reset_laundry()
        if wd.weekday == 0:
            self.cook_week = 0
        p = DayPlan()
        p.wash_start = 390 if wd.workday else 540
        p.dinner = cfg.weekly.dinner[wd.weekday]
        if (wd.weekday in cfg.weekly.shop_days or self.d in self.shop_add) and self.d not in self.shop_skip:
            p.shop = wd.wife_return if wd.workday and not cfg.people.wife.get("home") else 600
        p.leftover_lunch = self.carry_leftover_lunch
        self.carry_leftover_lunch = False
        p.portions = self.persons
        if not self.has_dryer:
            p.take_in_then = "indoor"
        wash_days = cfg.weekly.get("wash_days")
        if wash_days is not None and wd.weekday not in wash_days:
            p.wash = False
        if self.d in self.dinner_override:
            p.dinner, p.late_cook = self.dinner_override.pop(self.d)
        hb = cfg.get("habits")
        if hb:                                        # 暮らし方の選び方（lifestyles.py）。ふだんの家族にはない
            p.late_cook = p.late_cook or hb.late_cook
            p.method = None if hb.dry == "outdoor" else hb.dry
            if hb.battery in ("no_night", "evening"):
                self.no_night_days.add(self.d)
            if hb.battery == "evening":
                self.hold_days.add(self.d)
            if hb.battery == "night_full":
                self.night_charge[self.d] = self.cap
        self.appl, self.appl_next = [tuple(x) for x in self.appl_next], ()
        self.plan = p
        self.started = True
        # 食材が早く傷む（本当のこと。見えるのは傷みかけてから）
        if wd.spoil:
            cat, shift = wd.spoil
            cands = [l for l in self.inv if l.cat == cat and not l.frozen and l.true == l.label and l.label >= self.d + 2]
            if cands:
                lot = max(cands, key=lambda l: l.g)
                lot.true = max(self.d + 1, lot.label - shift)
        if self.d in self.ahead:
            from .propose import action_of
            ahead = dict(self.ahead)
            action_of(ahead.pop(self.d)).apply(self)
            self.ahead = ahead
        self._presence()

    # ------------------------------------------------------------ 食材
    def _consume(self, need: dict, allow_short=0.0, prio=()):
        """need を在庫から使う。表示の期限の近い順（先に使うと決めたものは最初）。足りない量を返す。"""
        short = 0.0
        d = self.d
        for cat, g in need.items():
            lots = [l for l in self.inv if l.cat == cat and l.true >= d and l.g > 0]
            lots.sort(key=lambda l: (l.id not in prio, l.frozen, l.label, l.id))
            for l in lots:
                if g <= 0:
                    break
                take = min(g, l.g)
                l.g -= take
                g -= take
            if g > 0:
                short += g
        self.inv = [l for l in self.inv if l.g > 0.5]
        return short

    def _fix_shortage(self, short, need_total, allow_frac):
        f = self.cfg.food
        if short > need_total * allow_frac:
            self.met["shortage_g"] += short
            yen = short * 1.2 * 1.3          # コンビニで買い足す（割高）
            self._food("extra_yen", yen)
            self.met["shopping_min"] += self.cfg.shopping_min.conbini
            self._rec("topup_yen", yen)
            self._rec("conbini_trips", 1)
            self._rec_shop("conbini", self.cfg.shopping_min.conbini)
        elif f.get("charge_shortage"):               # 少し足りない分も、ただにはしない（lifestyles.py・family_mix.py だけ）
            self._food("extra_yen", short * 1.2 * 1.3)
            self._rec("topup_yen", short * 1.2 * 1.3)

    def _chore(self, what, minutes):
        """家事の時間を足す。track=True なら、いつ出た家事かも覚えておく（evening.py が、だれが・何時にに割り振る）。"""
        self.met["chore_min"] += minutes
        self._rec(CHORE_COL.get(what, "min_other"), minutes)
        if self.track:
            self.clog.append((what, self.m, minutes))

    def _rec(self, key, v):
        """記録の欄に足すだけ（家の動きには使わない）。"""
        self.met[key] = self.met.get(key, 0.0) + v

    def _rec_shop(self, who, minutes):
        """買い物・注文の記録: だれが@何時何分:何分;"""
        self.met["shop_log"] = self.met.get("shop_log", "") + f"{who}@{self.m}:{minutes:g};"

    def _food(self, key, yen):
        self.met[key] += yen
        self.met["food_yen"] += yen

    def _meals_until(self, d_from, include_dinner_today, per_day=None):
        """d_from（今日）から次の買い物の日の前日までに要る量。per_day にリストを渡すと日ごとの量も入れる。"""
        cfg, f = self.cfg, self.cfg.food
        need = {c: 0.0 for c in CATS}
        shop_days = cfg.weekly.shop_days
        dd = d_from
        first = True
        while True:
            weekday = (self.wd.weekday + (dd - d_from)) % 7
            if not first and weekday in shop_days and dd not in self.shop_skip:
                break
            before = dict(need)
            if not first:
                for c, g in f.recipe.breakfast.items():
                    need[c] += g
                if weekday >= 5 or not cfg.get("works", True):
                    for c, g in f.recipe.lunch.items():
                        need[c] += g
            dinner = cfg.weekly.dinner[weekday]
            if (not first or include_dinner_today) and dinner == "handmade":
                k = (self.persons + self.plan.guests) / self.persons if first and self.plan.guests else 1
                for c, g in f.recipe.dinner.items():
                    need[c] += g * k
            if per_day is not None:
                per_day.append((dd, {c: need[c] - before[c] for c in CATS}))
            first = False
            dd += 1
            if dd - d_from > 7:
                break
        return need

    def _unmet(self, cat, per_day):
        """在庫をきちんと見たときに足りない量。期限までに使える日の分だけ在庫で埋める（Home OS の買い物リスト）。"""
        lots = sorted(([l.label if not l.frozen else 10 ** 9, l.g] for l in self.inv
                       if l.cat == cat and (l.frozen or l.label >= self.d)), key=lambda x: x[0])
        unmet = 0.0
        for dd, need in per_day:
            g = need[cat]
            for lot in lots:
                if g <= 0:
                    break
                if lot[0] >= dd and lot[1] > 0:
                    take = min(g, lot[1])
                    lot[1] -= take
                    g -= take
            unmet += max(0.0, g)
        return unmet

    def _shop(self, who, visibility, via_netsuper=False):
        f = self.cfg.food
        if self.d <= self.stock_aware_until or self.mode.startswith("careful"):
            visibility = 1.0          # しっかり者の家族は、いつも在庫を全部数えて、ちょうどのパック数で買う
        per_day = []
        need = self._meals_until(self.d, include_dinner_today=("dinner" not in self.done), per_day=per_day)
        bought = 0.0
        for c in CATS:
            if visibility >= 1.0:
                buy = self._unmet(c, per_day) * f.shop_buffer
            else:
                vis = sum(l.g * (f.frozen_visibility if l.frozen else visibility)
                          for l in self.inv if l.cat == c and l.label >= self.d)
                buy = need[c] * f.shop_buffer - vis
            if buy <= 0:
                continue
            pack = f.packs[c]
            if visibility >= 1.0:
                # Home OS の買い物リストは要る量が分かるので、いちばん近いパック数にする（端数を捨てにくい）
                g = max(pack if buy > pack * 0.5 else 0, round(buy / pack) * pack)
                if g <= 0:
                    continue
            else:
                g = -(-buy // pack) * pack            # 今までどおり: 足りないと困るので切り上げ
            self._add_lot(c, g, f.yen_per_g[c], self.d + f.shelf_days[c] - 1)
            yen = g * f.yen_per_g[c]
            self._food("grocery_yen", yen)
            bought += yen
        if via_netsuper:
            self._food("extra_yen", f.netsuper_fee)
            self._chore("net", 5)
            self._rec("delivery_yen", f.netsuper_fee)
            self._rec_shop("net", 5)
        else:
            x = self.cfg.shopping_min.get("rain_extra", 0)
            if x and self.wd.rain[self.m // 60]:
                self.rain_min = {**self.rain_min, who: x}
                self._presence()
            self.met["shopping_min"] += self._shop_min(who)
            self._rec("shop_trips", 1)
            self._rec_shop(who, self._shop_min(who))
            sale = self.wd.sale
            hb = self.cfg.get("habits")
            if sale and not (hb and hb.sale == "skip"):
                cat, g, disc = sale
                ppg = f.yen_per_g[cat] * (1 - disc)
                lot = self._add_lot(cat, g, ppg, self.d + f.shelf_days[cat] - 1)
                self._food("grocery_yen", g * ppg)
                self._obs("sale_bought", {"lot": lot.id, "cat": cat, "g": g, "discount": disc})
                if hb and hb.sale == "buy_less":       # 特売で買ったら、この先4日の買い物は在庫を見て減らす
                    self.stock_aware_until = max(self.stock_aware_until, self.d + 4)
                if hb and hb.freeze != "none":
                    self._freeze_part(lot, lot.g / 2)
            if hb and hb.freeze == "meat":             # 買ってきた肉のうち、日持ちより後に使う分を小分けして冷凍する
                last = self.d + f.shelf_days["meat"] - 1
                later = sum(x["meat"] for dd, x in per_day if dd > last)
                lot = max((l for l in self.inv if l.cat == "meat" and not l.frozen), key=lambda l: l.label, default=None)
                if lot and later > 0:
                    self._freeze_part(lot, min(lot.g, later))
        self._event("shopping_done", {"by": "netsuper" if via_netsuper else who, "yen": round(bought)})

    def _freeze_part(self, lot, g):
        if g < 20:
            return
        lot.g -= g
        nl = self._add_lot(lot.cat, g, lot.ppg, self.d + self.cfg.food.freeze_days)
        nl.frozen = True
        self._chore("freeze", self.cfg.chores.freeze)

    # ------------------------------------------------------------ 見えていること
    def _obs(self, kind, payload):
        o = {"type": kind, "day": self.d, "minute": self.m, **payload}
        self.obs.append(o)
        self._event(kind, payload)

    def _event(self, kind, payload):
        if self.record:
            # 小さい版と同じ共通の形（event_id・household_id・event_type・occurred_at・payload・schema_version）
            self.events.append({"event_id": f"{self.cfg.household_id}-{self.d}-{self.m}-{len(self.events)}",
                                "household_id": self.cfg.household_id, "event_type": kind,
                                "day": self.d, "occurred_at": self.m, "source": "virtual_home",
                                "payload": payload, "schema_version": 2})

    def _fc_change(self, day, fc) -> dict:
        """前に見た予報と「雨」「雨なし」が入れ替わっていたら、知らせに付ける。"""
        old, new = self.fc_note.get(day), said(fc)
        self.fc_note = {**{d: v for d, v in self.fc_note.items() if d >= self.d}, day: new}
        return {"changed": {"day": day, "from": old, "to": new}} if old and old["rain"] != new["rain"] else {}

    # ------------------------------------------------------------ 1ステップ
    def due(self, key, t):
        """t がこのステップの中（またはもう過ぎた）で、まだやっていなければ True。"""
        if t is None or key in self.done or self.m + self.dt <= t:
            return False
        self.done.add(key)
        return True

    def step(self):
        if self.m == 0 and not self.started:
            self._start_day()
        cfg, wd, p, m, dt = self.cfg, self.wd, self.plan, self.m, self.dt
        ch = cfg.chores
        f = cfg.food

        # --- 予報・連絡（見えていること）
        if self.dt == 5 or self.record:
            for t in FC_TIMES:
                if self.due(("fc", t), t):
                    self._obs("forecast", {"issued_at": t, "rain_p": wd.fc[t]["rain_p"], "cloud": wd.fc[t]["cloud"],
                                           **(self._fc_change(self.d, wd.fc[t]) if t == 300 else {})})
            if wd.surprise and wd.surprise[2] not in FC_TIMES and self.due(("nowcast", wd.surprise[2]), wd.surprise[2]):
                fc = wd.fc[wd.surprise[2]]
                self._obs("forecast", {"issued_at": wd.surprise[2], "rain_p": fc["rain_p"], "cloud": fc["cloud"], "nowcast": True})
            if self.due("dayahead", 1020) and self.d + 1 < len_world(self.world):
                nd = self.world.day(self.d + 1)
                self._obs("forecast_tomorrow", {"rain_p": nd.fc[DAY_AHEAD]["rain_p"], "cloud": nd.fc[DAY_AHEAD]["cloud"],
                                                **self._fc_change(self.d + 1, nd.fc[DAY_AHEAD])})
                if self.d + 2 < len_world(self.world):
                    two = self.world.day(self.d + 2).fc.get(TWO_AHEAD)
                    if two:
                        self._fc_change(self.d + 2, two)
            if wd.late_notice is not None and self.due("late", wd.late_notice):
                self._obs("late_notice", {"who": "husband", "eats_out": wd.husband_eats_out})
            if wd.wife_late_notice is not None and self.due("late_mama", wd.wife_late_notice):
                self._obs("late_notice_mama", {"who": "wife"})
            if wd.fever and wd.fever["first"] and self.due("call", wd.fever["call"]):
                self._obs("school_call", {"child": wd.fever["child"], "carer": wd.fever["carer"]})
            if wd.fever and not wd.fever["first"] and self.due("fever2", 420):
                self._obs("fever_continues", {"child": wd.fever["child"], "carer": wd.fever["carer"]})
            if self.cook_choice and self.cfg.get("cook") and wd.workday and wd.drink is None and p.dinner == "quick" \
                    and self.due("heading", wd.wife_return - 30):
                self._obs("heading_home", {"eta": self.away["wife"][0][1]})     # 独身: 「今から帰る」（家に着く時刻が分かる）
        if wd.drink is not None and self.due("drink", wd.drink):
            self._obs("drink_notice", {"who": "wife"})          # 独身: 急な飲み会・残業で夕食はいらない
        if wd.guests and self.due("guests", wd.guests[0]):
            # 老夫婦: 子や孫が夕食に来る。今までどおりは、30分後に歩いて買い足しに行き、人数分を手作りする
            n = wd.guests[1]
            p.guests = n
            p.portions += n
            if p.dinner == "handmade":
                p.extra_shop = wd.guests[0] + 30
            self._obs("guests_notice", {"n": n})
        if self.due("fridge", 420):
            for l in self.inv:
                if not l.seen and not l.frozen and l.true < l.label and l.true - self.d <= 1:
                    l.seen = True
                    if self.dt == 5 or self.record:
                        self._obs("food_spoiling", {"lot": l.id, "cat": l.cat, "g": round(l.g)})

        # --- 朝ごはん・残り物・昼
        bt = 405 if wd.workday else 450
        if self.due("breakfast", bt):
            self._meal_short(self._consume(dict(f.recipe.breakfast)))
            self._chore("breakfast", ch.breakfast)
            self.appl.append((bt, bt + 20, 0.8))
            self._rec("mach_cook_min", 20)
            lefts = [l for l in self.inv if l.cat == "leftover"]
            if lefts:
                if p.leftover_lunch:
                    for l in lefts:
                        l.g = 0
                    self._food("extra_yen", -f.lunch_out_yen)
                    self._chore("bento", 5)
                elif wd.leftover_eaten:
                    for l in lefts:
                        l.g = 0
                self.inv = [l for l in self.inv if l.g > 0.5]
        if not wd.workday and self.due("lunch", 720):
            self._meal_short(self._consume(dict(f.recipe.lunch)))
            self._chore("lunch", ch.lunch)
            self.appl.append((720, 750, 1.0))
            self._rec("mach_cook_min", 30)
        if wd.workday and wd.fever and self.due("sicklunch", 720) and self.home("sick", 720):
            short = self._consume(dict(f.recipe.sick_lunch))
            if f.get("charge_shortage"):
                self._meal_short(short)
            self._chore("sick_lunch", ch.sick_lunch)

        # --- 買い物
        if p.shop is not None and self.due("shop", p.shop):
            if p.shop_by == "wife" and self.carer == "wife" and self.home("wife", p.shop) and wd.workday and wd.fever:
                self._event("shopping_skipped", {"reason": "看病"})
            elif p.shop_by == "wife":
                self._shop("wife", f.shop_visibility)
        if p.husband_shop_at is not None and self.due(
                "hshop", wd.husband_return + 20 if p.husband_shop_at < 0 and wd.workday else max(0, p.husband_shop_at)):
            self._shop("husband", 1.0 if p.husband_list else 0.4)
        if p.extra_shop is not None and self.due("shop2", p.extra_shop):
            self._shop("wife", f.shop_visibility)
        if p.netsuper is not None and self.due("netsuper", p.netsuper):
            self._shop("wife", 1.0, via_netsuper=True)

        # --- 洗濯
        self._laundry(m)

        # --- 夕食
        self._dinner(m)

        # --- エネルギー
        self._energy(m)

        self.m += dt
        if self.m >= 1440:
            self._end_day()

    # ------------------------------------------------------------ 洗濯
    def _laundry(self, m):
        p, wd, ch, dt = self.plan, self.wd, self.cfg.chores, self.dt
        if not p.wash:
            return
        if self.ls == "none":
            if self.due("lmethod", p.wash_start - 15) and p.method is None:
                fc = latest_forecast(wd, m)
                h0 = p.wash_start // 60 + 1
                risk = max(fc["rain_p"][h0:18])
                p.method = ("dryer" if self.has_dryer else "indoor") if risk >= 0.5 else "outdoor"
            if m + dt > p.wash_start and self.adult_home(m) and m < 1260:
                self.ls, self.l_end = "wash", m + 60
                self._chore("wash_setup", ch.wash_setup)
                self.appl.append((m, m + 60, 0.4))
                self._rec("mach_wash_min", 60)
                if p.method is None:
                    p.method = "outdoor"
            return
        if self.ls == "wash":
            if m >= self.l_end:
                h = m // 60
                if p.method == "outdoor" and not wd.rain[h] and self.adult_home(m) and m < 900:
                    self.ls = "out"
                    self._chore("hang", ch.hang)
                    self._event("laundry_hung_out", {})
                elif p.method == "indoor" or not self.has_dryer:
                    self._hang_indoor(m)
                    self._chore("hang", ch.hang)
                else:
                    self._start_dryer(m, 120)
            return
        if self.ls == "out":
            h = m // 60
            raining = wd.rain[h]
            if raining:
                self.l_exp += dt
                if self.l_exp > 10:
                    self.l_wet = True
            # 取り込む人とタイミング
            if self.adult_home(m):
                if raining and self.rng.random() < 1 - 0.65 ** (dt / 5):
                    return self._take_in(m, "rain", "adult")
                if p.take_in_at is not None and m >= p.take_in_at:
                    return self._take_in(m, "plan", "adult")
                if self.l_prog >= 300:
                    return self._take_in(m, "dry", "adult")
                if m >= 960:
                    return self._take_in(m, "evening", "adult")
            if p.kid_take_in is not None and m >= p.kid_take_in and self.home("kids", m):
                return self._take_in(m, "kid", "kid")
            if not raining and not self.l_wet:
                rate = 1.0 if clear_kw(self.cfg, wd.month, m) > 0 else 0.3
                self.l_prog += dt * rate * (1.0 - 0.4 * wd.cloud[h])
            return
        if self.ls == "wet_wait":
            if self.adult_home(m):
                self._wet_found(m)
            return
        if self.ls == "wet_hold":                  # 濡れているのを見つけて、どうするか決めた次のステップ
            self._dryer_only(m) if p.wet_then == "dryer" else self._rewash(m)
            return
        if self.ls == "dryer":
            if m >= self.l_end:
                self._dried(m)
            return
        if self.ls == "indoor" and self.cfg.get("laundry") and m >= self.l_end and self.adult_home(m):
            self._dried(m)

    def _hang_indoor(self, m):
        """部屋干しを始める。外で乾いた分だけ短くなる。"""
        self.ls = "indoor"
        self.met["indoor"] = 1
        ld = self.cfg.get("laundry")
        if ld:
            need = max(0, int(ld.indoor_min * (1 - min(300.0, self.l_prog) / 300)) // 5 * 5)
            self.l_end = m + need
            self.appl.append((m, m + need, ld.fan_kw))
            self._rec("mach_fan_min", need)

    def _dried(self, m):
        self.ls, self.dry_at = "done", max(self.l_end, 0)
        ld = self.cfg.get("laundry")
        if ld and m >= ld.fold_before:
            self._fold_tomorrow()
        else:
            self._fold()

    def _fold_tomorrow(self):
        """たたむ家事を次の日へ回す。家事の分は今日のうちに数え、夕方の時間（evening.py）だけ次の日に入れる。"""
        if not self.l_folded:
            self.l_folded = True
            self.met["chore_min"] += self.cfg.chores.fold
            self._rec("min_laundry", self.cfg.chores.fold)
            self.fold_late = self.cfg.chores.fold

    def _start_dryer(self, m, minutes):
        minutes = max(15, int(minutes) // 5 * 5)
        self.ls, self.l_end = "dryer", m + minutes
        self.appl.append((m, m + minutes, 1.0))
        self._rec("mach_dryer_min", minutes)
        self.met["dryer_used"] = 1
        self._event("dryer_started", {"minutes": minutes})

    def _wet_found(self, m):
        """大人が、雨で濡れた洗濯物を見つけた。"""
        p = self.plan
        if not (self.wet_choice and self.has_dryer):
            return self._rewash(m)                 # 今までどおり: 必ず洗い直して乾燥機
        if self.auto_wet:
            then = p.wet_then or ("dryer" if self._wet_cost(m, "dryer") < self._wet_cost(m, "rewash") else "rewash")
            return self._dryer_only(m) if then == "dryer" else self._rewash(m)
        self.ls = "wet_hold"
        self._obs("laundry_wet", {"rain_min": self.l_exp})

    def _wet_minutes(self):
        """乾燥機だけのときの時間。雨に1時間当たると、それまでの乾きは帳消し。長く当たると水を多く含む [推測]。"""
        dry = self.l_prog * max(0.0, 1 - self.l_exp / 60)
        return 120 * (1 - min(300.0, dry) / 300) + 30 * min(1.0, self.l_exp / 120)

    def _wet_smell(self):
        return self.cfg.prefs_yen.get("wet_smell_10min", 30) * self.l_exp / 10

    def _wet_cost(self, m, then):
        c, yen = self.cfg.chores, self.cfg.weights.yen_per_chore_min
        if then == "dryer":
            return c.get("wet_dryer", 5) * yen + self._wet_minutes() / 60 * self.price(m) + self._wet_smell()
        return c.rewash * yen + (0.4 + 2.0) * self.price(m)

    def _dryer_only(self, m):
        self._chore("wet", self.cfg.chores.get("wet_dryer", 5))
        self.met["pref_yen"] += self._wet_smell()
        self._start_dryer(m, self._wet_minutes())
        self.l_prog, self.l_exp = 0.0, 0

    def _rewash(self, m):
        self._chore("wet", self.cfg.chores.rewash)
        self.appl.append((m, m + 60, 0.4))
        self._rec("mach_wash_min", 60)
        self.l_prog = 0.0
        self.l_exp = 0
        if not self.has_dryer:
            self.l_wet = False                           # 乾燥機がない家は、洗い直して（60分）部屋干し
            self._hang_indoor(m + 60)
            return
        self._start_dryer(m + 60, 120)
        # 洗い直しは 60分の洗濯のあと乾燥機。洗濯の電気は上で足した

    def _take_in(self, m, reason, by):
        p = self.plan
        self._event("laundry_taken_in", {"reason": reason, "by": by, "wet": self.l_wet, "dry": round(self.l_prog)})
        if self.l_wet:
            self.met["wet"] = 1
            if by == "adult":
                self._wet_found(m)
            else:
                self.ls = "wet_wait"
            return
        if self.l_prog >= 300:
            self.ls, self.dry_at = "done", m
            self.met["outdoor_dry"] = 1
            self._fold()
            return
        then = "indoor" if by == "kid" or not self.has_dryer else p.take_in_then
        if then == "indoor":
            self._hang_indoor(m)
        else:
            self._start_dryer(m, 120 * (1 - self.l_prog / 300))

    def _fold(self):
        if not self.l_folded:
            self.l_folded = True
            self._chore("fold", self.cfg.chores.fold)

    # ------------------------------------------------------------ 夕食
    def _dinner(self, m):
        p, wd, f, ch = self.plan, self.wd, self.cfg.food, self.cfg.chores
        if "dinner" in self.done:
            return
        if wd.drink is not None and m + self.dt > 1140:
            self.done.add("dinner")                   # 独身: 飲み会・残業で外で食べる（本当のこと）
            self._food("out_yen", f.drink_yen)
            self.met["dinner"] = "drink"
            return
        kind = p.dinner
        if kind == "out":
            if m + self.dt > 1080:
                self.done.add("dinner")
                self._food("out_yen", f.out_dinner_yen)
                self.met["dinner"] = "out"
            return
        if m + self.dt <= 1050:
            return
        if p.netsuper is not None and m < p.netsuper and kind in ("handmade", "stock", "simple"):
            return                                # 届くのを待つ
        if not self.adult_home(m):
            return                                # 大人が帰るのを待つ
        if p.husband_shop_at is not None and "hshop" not in self.done and kind in ("handmade", "stock") and m < 1170:
            have = sum(l.g for l in self.inv if l.cat in ("veg", "meat") and l.true >= self.d and not l.frozen)
            if have < 0.7 * (f.recipe.dinner["veg"] + f.recipe.dinner["meat"]):
                return                            # 材料が足りないときだけ、パパが買って帰るのを待つ
        if kind in ("handmade", "stock") and m >= self.cfg.weekly.get("quick_after", 1170) and not p.late_cook:
            kind = "quick"                        # 19:30 を過ぎたら惣菜にする（今までどおり。独身は 20:30）
        # 看病で買い物に行けず、材料が足りないときは惣菜（今までどおり）
        if kind == "handmade" and wd.fever and wd.workday and p.shop is not None and p.netsuper is None \
                and p.husband_shop_at is None and self.carer == "wife" and p.shop_by == "wife":
            have = sum(l.g for l in self.inv if l.cat in ("veg", "meat") and l.true >= self.d and not l.frozen)
            if have < 0.7 * (f.recipe.dinner["veg"] + f.recipe.dinner["meat"]):
                kind = "quick"
        self.done.add("dinner")
        if kind == "recipe":
            return self._cook_recipe(m)
        eaters = self.persons + p.guests
        if wd.workday and wd.husband_eats_out:
            eaters -= 1
        if kind == "quick":
            n = min(p.portions, eaters) if p.portions < self.persons else eaters
            self._food("quick_yen", f.quick_dinner_yen * n / self.persons)
            self._consume({"veg": f.quick_dinner_veg})
            self._chore("dinner", ch.dinner_quick)
            self.met["quick_dinners"] += 1
            self.met["dinner"] = "quick"
            if p.dinner in ("handmade", "stock"):
                self.met["pref_yen"] += self.cfg.prefs_yen.quick_instead
            return
        if kind == "simple":
            self.met["pref_yen"] += self.cfg.prefs_yen.get("simple_dinner", 150)     # 品数の少ない夕食 [推測。惣菜の300円の半分]
        scale = p.portions / self.persons
        need = {c: g * scale for c, g in f.recipe.dinner.items()}
        total = sum(need.values())
        short = self._consume(need, prio=p.priority)
        self._fix_shortage(short, total, 0.5 if kind == "stock" else 0.3)
        base = ch.get("dinner_simple", 35) if kind == "simple" else ch.dinner_handmade     # simple: 同じ材料を1皿にまとめる [推測]
        self._chore("dinner", base * self.skill() + ch.dishwasher)
        self._rec("min_cook", -ch.dishwasher)                 # 記録だけ: 夕食の分のうち、片付け（食洗機に入れる）を分ける
        self._rec("min_cleanup", ch.dishwasher)
        self.met["handmade_dinners"] += 1
        if self.cfg.get("habits") and m >= self.cfg.weekly.get("quick_after", 1170):
            self.met["pref_yen"] += self.cfg.prefs_yen.late_dinner      # 遅い夕食の不便（習慣で遅くても作る家）
        self._cooked()
        self.met["dinner"] = kind
        self.appl.append((m, m + 45, 1.2))
        dish = 1380 if p.dish_night else m + 90
        self.appl.append((dish, dish + 60, 0.75))
        self._rec("mach_cook_min", 45)
        self._rec("mach_dish_min", 60)
        if p.portions > eaters:
            g = f.leftover_g * (p.portions - eaters)
            self._add_lot("leftover", g, 0.0, self.d + 1)

    # 独身の自炊（cfg.cook があるときだけ）
    def skill(self):
        """調理の時間の倍率。作った回数が2倍になるたびに per_double 倍、floor まで [推測]。"""
        c = self.cfg.get("cook")
        if not c or not c.skill:
            return 1.0
        return max(c.floor, (max(1, self.cook_n) / c.start_n) ** math.log2(c.per_double))

    def _cooked(self, rid=None):
        c = self.cfg.get("cook")
        if not c:
            return
        self.cook_n += 1
        if self.cook_week < c.goal_per_week:          # 「自炊を増やしたい」（週の目標まで）を円に直した好み
            self.met["pref_yen"] -= c.goal_yen
            self.met["cook_bonus_yen"] += c.goal_yen
        self.cook_week += 1
        if rid:
            self.cook_recent = tuple(self.cook_recent[-3:]) + (rid,)

    def _meal_short(self, short):
        """朝・昼の材料が足りない分は、コンビニのパンなどで補う（割高）。自炊で朝の卵を使い切ると得、とならないように。"""
        if (self.cfg.get("cook") or self.cfg.food.get("charge_shortage")) and short > 5:
            self._food("extra_yen", short * 1.2 * 1.3)
            self._rec("topup_yen", short * 1.2 * 1.3)

    def _cook_recipe(self, m):
        c, f, r = self.cfg.cook, self.cfg.food, BY_ID[self.plan.recipe]
        if self.plan.recipe_buy:                      # 帰りにスーパーで1パック買い足す
            cat = self.plan.recipe_buy
            self._add_lot(cat, f.packs[cat], f.yen_per_g[cat], self.d + f.shelf_days[cat] - 1)
            self._food("grocery_yen", f.packs[cat] * f.yen_per_g[cat])
            self.met["shopping_min"] += c.buy_min
            self._rec_shop("buy", c.buy_min)
        self._fix_shortage(self._consume(dict(r["need"])), sum(r["need"].values()), 0.3)
        self._food("extra_yen", c.staple_yen)
        self._chore("dinner", r["minutes"] * self.skill() + self.cfg.chores.dishwasher)
        self._rec("min_cook", -self.cfg.chores.dishwasher)
        self._rec("min_cleanup", self.cfg.chores.dishwasher)
        self._rec("mach_cook_min", r["minutes"])
        self.met["pref_yen"] += max(0, m - c.tired_from) / 60 * c.tired_yen_hour
        self.met["handmade_dinners"] += 1
        self.met["recipe_dinners"] += 1
        self.met["dinner"] = "recipe"
        self.appl.append((m, m + r["minutes"], 1.2))
        self._cooked(r["id"])

    # ------------------------------------------------------------ エネルギー
    def price(self, m):
        t = self.cfg.energy.tariff
        h = m // 60
        base = t.night if (h >= 23 or h < 7) else t.day if h < 17 else t.evening
        e = self.cfg.energy
        return base * e.cpi_elec_2026[self.wd.month - 1] / e.cpi_elec_base

    def _base_kw(self, m):
        h = m // 60
        home = self.anyone_home(m)
        if h < 6:
            kw = 0.30
        elif h < 8:
            kw = 1.0 if home else 0.3
        elif h < 16:
            kw = 0.65 if home else 0.30
        elif h < 18:
            kw = 0.8 if home else 0.30
        elif h < 22:
            kw = 1.3 if home else 0.35
        else:
            kw = 0.6
        e = self.cfg.energy
        return kw * e.load_month_kwh[self.wd.month - 1] / self._month_mean * e.load_scale

    def _dog_kw(self, m):
        """犬の部屋の冷暖房の電気（kW）。留守の間の分だけを、家のふだんの使用量に足す（人がいる間の冷暖房は、統計の使用量に入っている）。
        先に冷やした（暖めた）ときは、いつもどおりとの差を、人がいる時間も数える。室温はどちらも安全な範囲から出さない。"""
        g, wd, hrs = self.cfg.dog, self.wd, self.dt / 60
        out = wd.temp[m // 60]
        sun = g.sun_kw * max(0.0, 1 - 0.75 * wd.cloud[m // 60]) if 480 <= m < 1020 else 0.0
        pre = self.plan.dog_pre
        used = []
        for i in (0, 1):
            lo, hi = g.safe
            if i == 0 and pre and pre[0] <= m < pre[1]:
                lo, hi = (g.safe[0], g.safe[0] + 0.5) if pre[2] == "cool" else (g.safe[1] - 0.5, g.safe[1])
            t0 = self.room[i]
            free = t0 + ((out - t0) * g.ua_kw + sun + g.inside_kw) * hrs / g.heat_kwh      # 何もしないときの室温
            q = max(-g.max_kw, min(g.max_kw, (min(hi, max(lo, free)) - free) * g.heat_kwh / hrs))      # ＋暖房 −冷房
            self.room[i] = free + q * hrs / g.heat_kwh
            cop = max(2.0, g.cop_cool - 0.08 * (out - 30)) if q < 0 else max(2.0, g.cop_heat + 0.08 * (out - 7))
            used.append(abs(q) / cop)
        if not g.safe[0] - 0.05 <= self.room[0] <= g.safe[1] + 0.05:
            self.met["dog_unsafe_min"] = self.met.get("dog_unsafe_min", 0) + self.dt
        kw = used[0] - used[1] + (0.0 if self.anyone_home(m) else used[1])
        self.met["dog_kwh"] = self.met.get("dog_kwh", 0.0) + kw * hrs
        return kw

    def _energy(self, m):
        dt, wd, e = self.dt, self.wd, self.cfg.energy
        hrs = dt / 60
        load = self._base_kw(m)
        if self.noise:
            load *= self.rng.uniform(0.9, 1.1)
        if self.room:
            load += self._dog_kw(m)
        end = m + dt
        for s, t, kw in self.appl:
            if s < end and t > m:
                load += kw * (min(t, end) - max(s, m)) / dt
        gen = solar_kw(self.cfg, wd.month, m + dt / 2, wd.cloud[m // 60])
        e_load, e_gen = load * hrs, gen * hrs
        met = self.met
        met["load_kwh"] += e_load
        met["solar_kwh"] += e_gen
        net = e_load - e_gen
        price = self.price(m)
        maxe = e.battery_kw * hrs
        h = m // 60
        # 夜の充電（提案で入る）。23時〜翌7時
        target = None
        if h >= 23:
            target = self.night_charge.get(self.d)
        elif h < 7:
            target = self.night_charge.get(self.d - 1)
        grid_charge = 0.0
        charging_window = target is not None
        if target is not None and self.soc < target:
            grid_charge = min(maxe, (target - self.soc) / self.eta)
            self.soc += grid_charge * self.eta
            met["grid_charge_kwh"] += grid_charge
        buy = sell = 0.0
        if net < 0:
            room = max(0.0, maxe - grid_charge)
            c = min(-net, room, (self.cap - self.soc) / self.eta)
            self.soc += c * self.eta
            sell = -net - c
        else:
            hold = ((self.d in self.hold_days and 7 <= h < 17)
                    or (h >= 23 and self.d in self.no_night_days)
                    or (h < 7 and self.d - 1 in self.no_night_days))
            dis = 0.0
            if not hold and not charging_window:
                dis = min(net, maxe, self.soc * self.eta)
                self.soc -= dis / self.eta
            buy = net - dis
        buy += grid_charge
        yen = buy * price - sell * e.tariff.sell
        met["buy_kwh"] += buy
        met["sell_kwh"] += sell
        if 17 <= h < 23:
            met["buy_evening_kwh"] += buy
        met["elec_yen"] += yen
        met["elec_buy_yen"] = met.get("elec_buy_yen", 0.0) + buy * price          # 記録だけ（買った分・売った分）
        met["elec_sell_yen"] = met.get("elec_sell_yen", 0.0) + sell * e.tariff.sell

    # ------------------------------------------------------------ 1日の終わり
    def _end_day(self):
        cfg, f, met = self.cfg, self.cfg.food, self.met
        was = self.ls
        if cfg.get("laundry"):
            if was in ("indoor", "dryer"):                # まだ乾いていない: たたむのは次の日
                self.dry_at = self.l_end
                self._fold_tomorrow()
        elif was == "indoor":
            self._fold()
        if was == "indoor":
            self.ls = "done"
        # 0時を過ぎて回る家電の電気は、次の日に入れる（12/16 まで、食洗機と乾燥機の分が消えていた）
        self.appl_next = tuple((max(0, a - 1440), b - 1440, kw) for a, b, kw in self.appl if b > 1440)
        d = self.d
        keep = []
        for l in self.inv:
            if l.true <= d and not (l.frozen and l.true > d):
                if l.cat == "leftover":
                    met["loss_leftover_g"] += l.g
                else:
                    met["loss_direct_g"] += l.g
                    self._rec("loss_yen", l.g * l.ppg)
            else:
                keep.append(l)
        self.inv = keep
        met["loss_plate_g"] += f.plate_waste_g_day
        self._food("extra_yen", f.const_day_yen)
        dim = days_in_month(self.wd.date)
        met["elec_yen"] += cfg.energy.tariff.basic_month / dim
        self._rec("elec_basic_yen", cfg.energy.tariff.basic_month / dim)
        self._chore("tidy", cfg.chores.cleaning + cfg.chores.misc)
        prefs = cfg.prefs_yen
        if met["dryer_used"]:
            met["pref_yen"] += prefs.dryer
        if met["indoor"]:
            met["pref_yen"] += prefs.indoor
        row = dict(met)
        row["day"] = d
        row["dry_at"] = self.dry_at
        row["date"] = self.wd.date.isoformat()
        row["soc_end"] = round(self.soc, 2)
        row["stock_g"] = round(sum(l.g for l in self.inv))
        row["stock_yen"] = round(sum(l.g * l.ppg for l in self.inv), 1)
        row["stock_frozen_g"] = round(sum(l.g for l in self.inv if l.frozen))
        if self.track:
            from .evening import timeline
            row["eve"] = timeline(self)
            self.carry = row["eve"]["carry_next"] + self.fold_late
            self.week_used["food"] += met["food_yen"]
            self.week_used["late"] += late_night(self.wd, row["eve"])
            self.week_used["easy"] += int(self.wd.workday and met["dinner"] in ("simple", "quick"))
        self.day_rows.append(row)
        for k, v in met.items():
            if isinstance(v, (int, float)):
                self.tot[k] = self.tot.get(k, 0) + v
        self.d += 1
        self.m = 0
        self.started = False

    def partial_into_tot(self):
        """途中の日の分も合計に入れた値（試し走りの終わりで使う）。

        12/15 まで、日付が変わった0時ちょうどで止めると**最後の日を2回数えていた**（met に終わった日の値が残るため）。
        既定で直した。前の数字を再現したいときだけ cfg.engine.fix_last_day = false。"""
        if self.cfg.engine.get("fix_last_day", True):
            return self.period_total()
        t = dict(self.tot)
        for k, v in self.met.items():
            if isinstance(v, (int, float)):
                t[k] = t.get(k, 0) + v
        return t

    def period_total(self):
        """写した時点から今までの合計（どの日も1回だけ数える）。"""
        t = dict(self.tot)
        if self.started:
            for k, v in self.met.items():
                if isinstance(v, (int, float)):
                    t[k] = t.get(k, 0) + v
        return t

    # ------------------------------------------------------------ まとめて動かす
    def run_until(self, day: int, minute: int = 0):
        while (self.d, self.m) < (day, minute):
            self.step()


def late_night(wd, eve) -> bool:
    """平日の家事が22時を過ぎた。だれも21:10までに帰れない日は、避けられないので数えない（week_trial_plan2.md と同じ）。"""
    if not wd.workday or eve["end"] <= 1320:
        return False
    back = [x for x in (wd.wife_return, wd.husband_return) if x is not None]
    return bool(wd.fever) or not back or min(back) + 50 <= 1320


def len_world(world) -> int:
    return len(world)


def days_in_month(date) -> int:
    import calendar
    return calendar.monthrange(date.year, date.month)[1]


def score_of(cfg, t: dict) -> float:
    """判断に使う点数（円に直したもの。小さいほど良い）。"""
    w = cfg.weights
    loss = t["loss_direct_g"] + t["loss_leftover_g"]
    return (t["elec_yen"] + t["food_yen"] + w.yen_per_chore_min * (t["chore_min"] + t["shopping_min"])
            + w.yen_per_loss_g * loss + t["pref_yen"])

"""家の状態の写し（house_state イベントの中身）。

仮想の家（homeos.house.House）は、本当のこと（World: 本当の天気・帰宅時刻・日持ち）を持っている。
Fabric に渡すのは **見えていることだけ** にする:
  - 家の今の状態: 蓄電池の残り、冷蔵庫の中身（表示の期限と見た目）、今日の段取り、洗濯の状態、今日の分の成績
  - 今日の暦は、今の時刻までに分かったことだけ（出た予報・届いた連絡・もう過ぎた時間の天気）
  - 明日から先は、日付と曜日だけ（17時を過ぎたら「明日の予報」も）
ノートブックはこれを House に戻して、場面の見張り役（scenes.Watcher）とエンジン（engine.recommend）を呼ぶ。

エンジンが本当に「見えていること」だけで判断しているなら、写しから戻した家でも、元の家でも、同じ勧めになる。
これはテスト（tests/test_live.py）で確かめている。
"""
from __future__ import annotations

import datetime as dt
import random

from homeos.house import DayPlan, House, Lot
from homeos.world import DAY_AHEAD, DayTruth

# 写さないもの（本当のことにつながるもの・大きいだけで要らないもの）
SKIP = {"cfg", "world", "wd", "obs", "events", "day_rows", "rng", "record", "tot", "away", "carer"}
FUTURE = 10 ** 6          # 「まだ分からない」帰宅時刻（engine の `m >= 帰宅時刻` が偽になる値）

# 今日の天気の種類（晴れ・曇り・雨）は、朝のうちは本当は分からない。12/15 までのエンジンはこれを読んでいたので、
# 同じ判断にするため見えているとみなして渡していた。エンジンが直り（予報から引いた今日の天気で決める）、もう読まないので渡さない。
# True に戻すと本当の種類を渡す（比べる用）。
KIND_VISIBLE = False


# ---------------------------------------------------------------- JSON にする・戻す
def enc(v):
    if isinstance(v, Lot):
        return {"__lot": [v.id, v.cat, v.g, v.ppg, v.label, v.true, v.frozen, v.seen]}
    if isinstance(v, DayPlan):
        return {"__plan": {k: enc(getattr(v, k)) for k in DayPlan.__slots__}}
    if isinstance(v, (set, frozenset)):
        return {"__set": sorted((enc(x) for x in v), key=repr)}
    if isinstance(v, tuple):
        return {"__tuple": [enc(x) for x in v]}
    if isinstance(v, dt.date):
        return {"__date": v.isoformat()}
    if isinstance(v, dict):
        if all(isinstance(k, str) and not k.startswith("__") for k in v):
            return {k: enc(x) for k, x in v.items()}
        return {"__dict": [[enc(k), enc(x)] for k, x in v.items()]}
    if isinstance(v, list):
        return [enc(x) for x in v]
    return v


def dec(v):
    if isinstance(v, list):
        return [dec(x) for x in v]
    if not isinstance(v, dict):
        return v
    if "__lot" in v:
        return Lot(*v["__lot"])
    if "__plan" in v:
        p = DayPlan()
        for k, x in v["__plan"].items():
            setattr(p, k, dec(x))
        return p
    if "__set" in v:
        return {_hashable(dec(x)) for x in v["__set"]}
    if "__tuple" in v:
        return tuple(dec(x) for x in v["__tuple"])
    if "__date" in v:
        return dt.date.fromisoformat(str(v["__date"])[:10])  # Kusto の dynamic は日付を datetime に変える
    if "__dict" in v:
        return {_hashable(dec(k)): dec(x) for k, x in v["__dict"]}
    return {k: dec(x) for k, x in v.items()}


def _hashable(x):
    return tuple(_hashable(y) for y in x) if isinstance(x, list) else x


# ---------------------------------------------------------------- 見えている暦
def mask_day(t: DayTruth, now_d: int, now_m: int) -> dict:
    """1日分の暦のうち、(now_d 日目, now_m 分) の時点で見えていることだけを残す。"""
    v = {k: None for k in DayTruth.__slots__}
    v.update(d=t.d, date=t.date, month=t.month, weekday=t.weekday, workday=t.workday, fc={})
    if t.d > now_d:                           # 明日から先: 日付と曜日だけ。17時を過ぎたら明日の予報
        if t.d == now_d + 1 and now_m >= 1020 and DAY_AHEAD in t.fc:
            v["fc"] = {DAY_AHEAD: t.fc[DAY_AHEAD]}
        return v
    cut = 1440 if t.d < now_d else now_m
    v["kind"] = t.kind if KIND_VISIBLE else None
    v["cloud"] = [c if h <= cut // 60 else None for h, c in enumerate(t.cloud)]
    v["rain"] = [r if h <= cut // 60 else None for h, r in enumerate(t.rain)]
    v["fc"] = {k: f for k, f in t.fc.items() if k <= cut}
    known = lambda x: x is not None and x <= cut          # noqa: E731
    if t.workday:
        # いない人（独身の家の夫など）は None のまま。いる人は、帰ってくるまで「まだ分からない」
        for k in ("husband_return", "wife_return"):
            x = getattr(t, k)
            v[k] = None if x is None else (x if known(x) else FUTURE)
    v["late_notice"] = t.late_notice if known(t.late_notice) else None
    v["wife_late_notice"] = t.wife_late_notice if known(t.wife_late_notice) else None
    if known(t.late_notice) or known(t.husband_return):
        v["husband_eats_out"] = t.husband_eats_out
    if known(t.drink):                         # 独身: 急な飲み会・残業の連絡（来たら分かる）
        v["drink"] = t.drink
    if t.guests and known(t.guests[0]):        # 老夫婦: 子や孫が夕食に来る連絡（来たら分かる）
        v["guests"] = t.guests
    fv = t.fever
    if fv and (fv["first"] is False or known(fv["call"])):
        v["fever"] = dict(fv)
    return v


class VisibleWorld:
    """Home OS から見える暦（必要な日だけ）。engine と scenes は World と同じように day(d)・len() で読む。"""

    def __init__(self, days: dict, length: int):
        self.days, self.length = days, length

    def day(self, d):
        return self.days[d]

    def __len__(self):
        return self.length


def visible_world_json(world, now_d: int, now_m: int, from_d: int, horizon: int = 8) -> dict:
    days = {}
    for d in range(from_d, min(len(world), now_d + horizon + 1)):
        days[str(d)] = enc(mask_day(world.day(d), now_d, now_m))
    return {"len": len(world), "days": days}


def visible_world_from(js: dict) -> VisibleWorld:
    days = {}
    for k, v in js["days"].items():
        v = dec(v)
        days[int(k)] = DayTruth(**v)
    return VisibleWorld(days, js["len"])


# ---------------------------------------------------------------- 家の写し
def house_state(h: House) -> dict:
    """家の今の状態（見えていることだけ）を JSON にできる形で返す。"""
    st = {k: enc(v) for k, v in h.__dict__.items() if k not in SKIP}
    st["wd_d"] = h.wd.d
    st["world"] = visible_world_json(h.world, h.d, h.m, from_d=min(h.wd.d, h.d))
    return st


def summary(h: House) -> dict:
    """KQL の見張り役が読む、家の状態の要約（house_state の payload.summary）。"""
    return {"day": h.d, "minute": h.m, "laundry": h.ls, "method": h.plan.method, "soc": round(h.soc, 3),
            "cap": h.cap, "dinner": h.plan.dinner, "dinner_done": "dinner" in h.done,
            "stock_g": round(sum(l.g for l in h.inv))}


def restore(st: dict, cfg) -> House:
    """house_state から House を作り直す（ノートブック側）。"""
    h = House.__new__(House)
    for k, v in st.items():
        if k in ("wd_d", "world"):
            continue
        setattr(h, k, dec(v))
    h.cfg = cfg
    h.world = visible_world_from(st["world"])
    h.wd = h.world.day(st["wd_d"])
    h.rng = random.Random(12345)
    h.obs, h.events, h.day_rows = [], [], []
    h.record = False
    h.tot = {k: 0 for k in h.met}
    h._presence()
    return h

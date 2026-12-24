"""D（家全体＋選び直す）の選び方。6つの家（homeos/explore/six_homes.py）の関数をそのまま呼ぶ。式は書き直さない。

  - 家と暦: six_homes.make（決めた習慣 C の1時間○円を入れた設定）
  - 選ぶ場面: propose.KINDS（予報が変わった・雨・発熱・パパとママの遅い帰り）で、数える期間の中、選べる行動が2つ以上
  - 選び方: six_homes.plan_family（行動ごとの見込みを試し走りで出し、pick で「お金＋1時間○円×時間」が最小、守る条件を破る見込みが増えないもの）
  - 行動の入れ方: propose.action_of(key).apply（six_homes.life と同じ。_presence は呼ばない）

エンジンの版は 00720da（HOMEOS_ENGINE=d）。家（手元）と司令塔（Fabric の nb_homeos_live_d）の両方で、このファイルを使う。
"""
from __future__ import annotations

from explore import six_homes as S
from homeos import propose
from homeos.house import House
from homeos.scenes import Watcher

NAME = "D 家全体＋選び直す（1時間{:,}円）"


def setup(cal: str, seed: int, price: int):
    """→ cfg, world, rule, a, b（a〜b が数える期間。six_homes.life と同じ）。"""
    hb, rule = S.homes("family")[NAME.format(price)]
    cfg, world = S.make("family", cal, seed, hb)
    a, b = S.span(world, 365)
    return cfg, world, rule, a, b


def new_house(cfg, world) -> House:
    h = House(cfg, world)                    # six_homes.life と同じ（mode は baseline のまま）
    h.track, h.cook_choice = True, False
    return h


def watcher(cfg) -> Watcher:
    return Watcher(cfg, daily=False, changed=True)


def in_scope(h, sc, a, b) -> bool:
    """D が選び直す場面か（six_homes.life と同じ条件。選べる行動の数は別に数える）。"""
    nxt = bool(sc.context.get("next"))
    return sc.kind in propose.KINDS and a <= h.d + nxt < b


def n_choices(h, sc) -> int:
    ch = (propose.choices_next if sc.context.get("next") else propose.choices)(h)
    n = 1
    for k in propose.PARTS:
        n *= 1 + len(ch[k])
    return n


def label(h, sc, key) -> str:
    if key == "keep":
        return "今のまま"
    ch = (propose.choices_next if sc.context.get("next") else propose.choices)(h)
    return propose.label_of(ch, propose.parse(key))


def decide(h, sc, rule) -> dict:
    """→ {chosen, label, n_choices, n_ok, d_yen, d_time, d_broken}。選べる行動が1つなら「今のまま」。"""
    n = n_choices(h, sc)
    if n < 2:
        return {"chosen": "keep", "label": "今のまま", "n_choices": n, "n_ok": None, "d_yen": None, "d_time": None, "d_broken": None}
    key, d, ok = S.plan_family(h, sc, rule)
    return {"chosen": key, "label": label(h, sc, key), "n_choices": n, "n_ok": ok, "d_yen": d["yen"], "d_time": d["time"], "d_broken": d["broken"]}


def apply(h, key: str):
    if key != "keep":
        propose.action_of(key).apply(h)


def message(sc, r: dict, price: int) -> str:
    if r["d_yen"] is None:
        return f"{sc.title}。選べる行動がないので、今のまま。"
    if r["chosen"] == "keep":
        return f"{sc.title}。今のままがいちばん良い（お金＋1時間{price:,}円×時間で比べた）。"
    return (f"{sc.title}。{r['label']}。今のままと比べて、お金 {r['d_yen']:+,.0f}円・時間 {r['d_time']:+,.0f}分の見込み"
            f"（お金＋1時間{price:,}円×時間がいちばん小さく、守る条件を破る見込みが増えない）。")

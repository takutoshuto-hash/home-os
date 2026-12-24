"""家族が勧めを「受ける／断る」の入口。決めるのは家族（経営者）で、Home OS は勧めるだけ。

  act = chosen_action(sc, rec, accept=True)     # 受ける → 勧めた行動
  act = chosen_action(sc, rec, accept=False)    # 断る   → 「このまま」（今の段取りを続ける）
  act = chosen_action(sc, rec, choice="three")  # 別の選択肢を自分で選ぶ
  act.apply(h); h._presence()                   # 家に入れる（今までと同じ）

断ったときは Watcher.reopen(sc) も呼ぶ。同じ日に次の予報などが来たら、また勧めを計算する。
1年を回すときは year.run(..., accept=関数)。関数は (h, sc, rec) を受け取って True／False を返す。
Fabric でつなぐときは、勧めの行の chosen を choice_key(...) の返り値に置き換えて LiveHome.apply に渡せばよい。
"""
from __future__ import annotations

import random


def choice_key(sc, rec, accept: bool = True, choice: str | None = None) -> str:
    """家に入れる行動の鍵。choice（自分で選んだ選択肢）があればそれ、断ったら「このまま」。"""
    key = choice or (rec["chosen"] if accept else sc.actions[0].key)
    if key not in {a.key for a in sc.actions}:
        raise KeyError(f"この場面にない行動: {key}（選べるのは {[a.key for a in sc.actions]}）")
    return key


def chosen_action(sc, rec, accept: bool = True, choice: str | None = None):
    key = choice_key(sc, rec, accept, choice)
    return next(a for a in sc.actions if a.key == key)


# ---------------------------------------------------------------- 比べる用の家族
def at_rate(p: float, seed: int = 0):
    """p の割合で勧めを受ける家族。「このまま」の勧めは断りようがないので、いつも受ける。"""
    rng = random.Random(seed * 101 + 7)

    def f(h, sc, rec):
        return not rec["changed"] or rng.random() < p
    return f


def no_extra_work(h, sc, rec):
    """家事と買い物が増える勧めだけ断る家族。"""
    d = next(o for o in rec["options"] if o["key"] == rec["chosen"])["delta"]
    return d["chore_min"] + d["shopping_min"] <= 1

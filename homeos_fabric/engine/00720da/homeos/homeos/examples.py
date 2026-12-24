"""あるある5場面それぞれの見本の出力（記事のスクショ用）。

1年を Home OS で回しながら、場面ごとに「記事で見せたい形」の1件を選んで、
examples/ に JSON と Markdown で書き出す。選び方は PICK（例: 雨は平日で上の子に頼める日）。

  python -m homeos.examples --seed 1
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .config import load_household
from .engine import render_md
from .recipes import BY_ID
from .world import World
from .year import run

ORDER = ["rain", "fever", "late", "late_mama", "food_spoil", "food_sale", "battery", "daily"]
ORDER_HH = {"single": ["cook", "drink", "food_sale"], "elderly": ["guests", "rain"]}   # 独身・老夫婦の見本
NAME_HH = {"single": "独身（家事をあまりしない会社員の男性・集合住宅・太陽光と蓄電池なし）", "elderly": "老夫婦（2人とも無職・戸建・太陽光と蓄電池なし）"}


def _good(sc, rec):
    """記事に向く場面か（得があって、選択肢がそろっている）。点が高いほど良い。"""
    c = sc.context
    keys = [o["key"] for o in rec["options"]]
    pts = (5 if rec["changed"] else 0) + min(rec["gain_yen"], 400) / 100
    if sc.kind == "rain":
        pts += 3 if "kid" in keys else 0
        pts += 2 if c.get("laundry") == "out" else 0
    if sc.kind == "fever":
        pts += 5 if c.get("shop_day") and c.get("carer") == "wife" and not c.get("second_day") else -5
    if sc.kind == "cook":
        pts += (3 if rec["chosen"].startswith("cook:") else 0) + (2 if any(k.startswith("buy:") for k in keys) else 0)
    if sc.kind in ("drink", "guests"):
        pts += 3 if rec["chosen"] not in ("keep", "netsuper") else 0
    if sc.kind == "food_spoil":
        pts += 2 if c.get("cat") == "veg" else 0
    return pts


def collect(cfg, seeds, days=365, order=None):
    order = order or ORDER
    best = {}
    for seed in seeds:
        world = World.generate(cfg, seed=seed, ndays=days)

        def keep(h, sc, rec):
            p = _good(sc, rec)
            if sc.kind not in best or p > best[sc.kind][0]:
                best[sc.kind] = (p, seed, rec)
        run(cfg, world, "homeos", days, on_scene=keep, new_scenes=cfg.get("household") == "single")
        if all(k in best and best[k][0] >= 5 for k in order if k not in ("daily", "late_mama")):
            break
    return best


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--days", type=int, default=365)
    ap.add_argument("--household", choices=["family", "single", "elderly"], default="family")
    a = ap.parse_args(argv)
    cfg = load_household(a.household)
    if a.household != "family":
        return main_household(cfg, a)
    best = collect(cfg, [a.seed, a.seed + 1, a.seed + 2], a.days)
    out = Path(__file__).resolve().parents[1] / "examples"
    out.mkdir(exist_ok=True)
    md = ["# あるある5場面の見本（Home OS の出力）", "",
          "仮想の家（よくある家族）を1年回して、場面ごとに1件を選んだもの。数字はすべて仮想の家のシミュレーション。",
          "料金は架空の時間帯別料金表（実在の電力会社の料金ではない）。",
          "最後の「今日の段取り」は、あるあるとは別に毎朝5時に1回出す蓄電池の使い方の提案。", ""]
    for k in ORDER:
        if k not in best:
            md.append(f"（{k} は見つからなかった）\n")
            continue
        _, seed, rec = best[k]
        rec = {**rec, "seed": seed}
        (out / f"scene_{rec['no']}_{k}.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
        md += [render_md(rec), f"\n（暦 seed={seed}）", ""]
    (out / "README.md").write_text("\n".join(md), encoding="utf-8")
    print("\n".join(md))



def main_household(cfg, a):
    """独身・老夫婦の見本→ examples/<household>/"""
    order = ORDER_HH[a.household]
    best = collect(cfg, [a.seed, a.seed + 1, a.seed + 2], a.days, order)
    out = Path(__file__).resolve().parents[1] / "examples" / a.household
    out.mkdir(parents=True, exist_ok=True)
    md = [f"# {NAME_HH[a.household]}の見本（Home OS の出力）", "",
          "ファミリーと同じエンジン・同じ暦（天気）で、家族の設定（family.json の代わりに "
          f"{a.household}.json）だけを変えて1年回し、場面ごとに1件を選んだもの。数字はすべて仮想の家のシミュレーション。", ""]
    for k in order:
        if k not in best:
            md.append(f"（{k} は見つからなかった）\n")
            continue
        _, seed, rec = best[k]
        rec = {**rec, "seed": seed, "household": a.household}
        (out / f"scene_{rec['no']}_{k}.json").write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
        md += [render_md(rec)]
        if k == "cook" and ":" in rec["chosen"]:
            r = BY_ID[rec["chosen"].split(":")[1]]
            md += ["", f"勧めたレシピ「{r['name']}」（約{r['minutes']}分。{'・'.join(r['items'])}）: {r['how']}。"]
        md += [f"\n（暦 seed={seed}）", ""]
    (out / "README.md").write_text("\n".join(md), encoding="utf-8")
    print("\n".join(md))


if __name__ == "__main__":
    main()

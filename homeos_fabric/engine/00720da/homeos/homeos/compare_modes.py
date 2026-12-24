"""「変化のたびに計算し直す価値」を見る比較（ファミリー、暦3つ、1年ずつ）。

  1 今までどおり   提案なし
  2 1日1回         朝5時に1回だけ計算して決める（5時までに見えている場面だけ）。昼の変化は家族の判断どおり（このまま）。
                   夜に起きた食材の場面（特売で買いすぎ・傷みかけ）は、次の朝5時の計算で決める
  3 1日1回＋通知   2に加えて、昼の変化の知らせは届く。ただし計算し直さず、決まった動きをする
                   （雨予報なら必ず取り込む、パパが遅いなら必ず3人分、特売なら必ず半分冷凍 など。RULES）
  4 Home OS        変化のたびに計算し直す（year.run の homeos と同じ）
  5 神さま         同じエンジン・同じ行動の中から、本当の未来（天気・帰りの時刻・傷み）を1通りだけ見て選ぶ上限

どの場面で差が出るかは、「1日1回」に場面の種類を1つずつ足して計算し直させた回し方（1日1回＋雨 など）で見る。

  python -m homeos.compare_modes --seeds 1 2 3      → out/compare_modes.md・out/compare_modes.csv
"""
from __future__ import annotations

import argparse
import copy
import random
import time
from pathlib import Path

from . import engine
from .config import load
from .engine import recommend, sample_future
from .house import House
from .scenes import TITLES, Watcher
from .world import World, hm
from .year import day_table, summarize, write_csv

MORNING = 300                                   # 朝5時の計算で見えている場面（5:00の予報まで）
DEFER = ("food_spoil", "food_sale")             # 1日1回: 夜の食材の場面は次の朝の計算に回す
# 1日1回＋通知の「決まった動き」。先にあるものを選ぶ（なければこのまま）
RULES = {
    "rain": ["now_indoor", "indoor", "kid", "wife_early"],   # 雨予報なら必ず取り込む（家にいなければ子かママ）
    "fever": ["stock"],                                      # お迎えなら、在庫で作る献立に
    "late": ["three"],                                       # パパが遅いなら、3人分だけ作る
    "late_mama": ["keep"],                                   # ママが遅いなら、19:30 を過ぎたら惣菜（いつもどおり）
    "food_spoil": ["freeze"],                                # 傷みかけなら冷凍
    "food_sale": ["freeze_half"],                            # 買いすぎたら半分冷凍
    "battery": ["night_need"],                               # 明日が曇りなら、今夜足りない分をためる
    "drink": ["freeze"], "guests": ["list"],
}
RULE_JA = {
    "rain": "雨予報なら必ず取り込む（家にいれば今すぐ部屋干し、いなければ上の子に頼む／ママが早く帰る）",
    "fever": "お迎えの電話なら、在庫で作る献立にする（買い物はやめる）",
    "late": "パパが遅い（夕飯いらない）なら、3人分だけ作る",
    "late_mama": "ママが遅いなら、19:30 を過ぎたら惣菜（いつもどおり）",
    "food_spoil": "傷みかけた野菜は冷凍する",
    "food_sale": "特売で買いすぎたら、半分を冷凍する",
    "battery": "明日が曇りの予報なら、今夜23時から足りない分をためる",
}
GROUPS = [("rain", ("rain",), "雨（外干しのあとに雨予報）"),
          ("late", ("late", "late_mama"), "帰りが遅い（パパ・ママ）"),
          ("fever", ("fever",), "子の発熱"),
          ("food", ("food_spoil", "food_sale"), "食材（傷みかけ・特売）"),
          ("battery", ("battery",), "蓄電池（明日が曇り）")]
ALL = None


def recommend_god(h, sc):
    """神さま: 同じ行動の中から、本当の未来を1通り見て、いちばん点数の良いものを選ぶ。"""
    cfg = h.cfg
    H = (cfg.engine.food_horizon_days if sc.kind.startswith("food") or sc.kind in ("drink", "guests")
         else cfg.engine.daily_horizon_days if sc.kind == "daily" else cfg.engine.horizon_days)
    fw = sample_future(h, random.Random(h.d * 1440 + h.m), H)     # 年の終わりより先の日だけ、見えていることから作る
    n = len(h.world)
    for d in list(fw.days):
        if d < n:
            fw.days[d] = copy.deepcopy(h.world.day(d))
    blind = engine._blind_lots
    engine._blind_lots = lambda *a: None                          # 傷みの本当の日も見える
    try:
        raw = engine.simulate(h, sc, [fw], H, cfg.engine.dt_min)
    finally:
        engine._blind_lots = blind
    base = sc.actions[0].key
    best = min(raw, key=lambda k: (raw[k][0]["score"], k != base))
    return {"chosen": best, "gain_yen": round(raw[base][0]["score"] - raw[best][0]["score"])}


def run_mode(cfg, world, mode, ndays=365, live=ALL, notify=False, god=False):
    """mode: baseline / plan（1日1回・＋通知・Home OS・神さま・場面を1つずつ足したもの）。
    live: 変化のたびに計算し直す場面の種類（ALL=全部）。"""
    h = House(cfg, world, "baseline" if mode == "baseline" else "homeos")
    watcher = Watcher(cfg, daily=mode != "baseline" and cfg.energy.battery_kwh > 0)
    log, pending, morning_done = [], [], -1
    t0 = time.perf_counter()
    while h.d < ndays:
        h.step()
        if pending and h.d > morning_done and h.m >= MORNING and h.d > pending[0].day:
            # 朝5時の計算: 夜に起きた食材の場面をここで決める
            morning_done = h.d
            for sc in pending:
                act = _decide(h, sc, god)
                act.apply(h)
                h._presence()
                log.append(_entry(h, sc, act, "morning_next"))
            pending = []
        if not h.obs:
            continue
        obs, h.obs = h.obs, []
        for sc in watcher.detect(h, obs):
            how = "keep"
            if mode == "baseline":
                act = sc.actions[0]
            elif live is ALL or sc.kind in live or sc.minute <= MORNING or sc.kind == "daily":
                act = _decide(h, sc, god)
                how = "engine"
            elif notify:
                keys = [a.key for a in sc.actions]
                k = next((k for k in RULES.get(sc.kind, []) if k in keys), keys[0])
                act = next(a for a in sc.actions if a.key == k)
                how = "rule"
            else:
                act = sc.actions[0]
                if sc.kind in DEFER:
                    pending.append(sc)
                    how = "deferred"
            act.apply(h)
            h._presence()
            log.append(_entry(h, sc, act, how))
    return h, log, round(time.perf_counter() - t0, 1)


def _decide(h, sc, god):
    rec = recommend_god(h, sc) if god else recommend(h, sc, seed=0)
    return next(a for a in sc.actions if a.key == rec["chosen"])


def _entry(h, sc, act, how):
    return {"day": sc.day, "date": h.world.day(sc.day).date.isoformat(), "time": hm(sc.minute), "scene": sc.kind,
            "no": sc.no, "action": act.key, "label": act.label, "how": how,
            "options": "|".join(a.key for a in sc.actions)}


MODES = [("baseline", "今までどおり", {}),
         ("daily1", "1日1回", {"live": set()}),
         ("daily1_notify", "1日1回＋通知", {"live": set(), "notify": True}),
         ("homeos", "Home OS", {}),
         ("god", "神さま", {"god": True})]
ROWS = [("点数（日・小さいほど良い）", "score_day", ",.0f"), ("電気代（月・円）", "elec_yen_month", ",.0f"),
        ("食費（月・円）", "food_yen_month", ",.0f"), ("食品ロス（人・日・g）", "loss_g_person_day", ",.1f"),
        ("家事（日・分）", "chore_min_day", ",.1f"), ("買い物（日・分）", "shopping_min_day", ",.1f"),
        ("洗濯物が濡れた日（年）", "wet_days", ",.0f"), ("惣菜の夕食（年）", "quick_dinners", ",.0f")]


def run_all(seeds, groups=True, god=True):
    cfg = load()
    res = {}
    for s in seeds:
        world = World.generate(cfg, seed=s)
        r = res[s] = {}
        todo = [m for m in MODES if god or m[0] != "god"]
        if groups:
            todo += [(f"daily1+{g}", f"1日1回＋{ja}だけ計算し直す", {"live": set(kinds)}) for g, kinds, ja in GROUPS]
        for key, name, kw in todo:
            mode = "baseline" if key == "baseline" else "plan"
            h, log, sec = run_mode(cfg, world, mode, **kw)
            summ = summarize(cfg, day_table(cfg, world, h.day_rows, log, key))
            summ["log"] = log
            summ["sec"] = sec
            r[key] = summ
            print(f"seed {s} {name}: 点数 {summ['score_day']:,} 電気代 {summ['elec_yen_month']:,} "
                  f"食費 {summ['food_yen_month']:,} ロス {summ['loss_g_person_day']} ({sec}s)", flush=True)
    return res


def _avg(res, key, k):
    return sum(r[key][k] for r in res.values()) / len(res)


def write_md(res, out: Path):
    seeds = list(res)
    names = [(k, n) for k, n, _ in MODES if k in res[seeds[0]]]
    sl = "／".join(str(s) for s in seeds)
    md = ["# 変化のたびに計算し直す価値（ファミリー、同じ暦で1年ずつ）", "",
          f"暦（天気・出来事）seed={sl} のそれぞれで、同じ暦を5つの暮らし方で1年ずつ回した。数字はすべて仮想の家のシミュレーション。"
          "表の数字は「seed 1／2／3」の順。", "",
          "- **今までどおり**: 提案なし。",
          "- **1日1回**: 朝5時に1回だけ計算する。そのとき見えている場面（今日の段取り＝蓄電池の使い方、5時の予報で雨なら干し方）だけを決める。"
          "昼の変化（雨予報への変化・遅くなる連絡・お迎えの電話・冷蔵庫の傷み）は知らないので、家族はいつもどおりに動く。"
          "夜の食材の場面（特売で買いすぎ）と朝7時の冷蔵庫の傷みは、次の朝5時の計算で決める。",
          "- **1日1回＋通知**: 1日1回に加えて、昼の変化の知らせは届く。ただし計算し直さず、決まった動きをする（下の「決まった動き」）。",
          "- **Home OS**: 変化の知らせが来るたびに、その場で未来を10通り作って計算し直す（Eventstream で知らせを受けて動く形）。",
          "- **神さま**: 同じエンジン・同じ行動の中から、本当の未来（天気・帰りの時刻・食材の傷む日）を見て選ぶ。情報が完全なときの上限の目安。", ""]
    md += ["## 1年の比較", "", "| | " + " | ".join(n for _, n in names) + " |", "|---|" + "--:|" * len(names)]
    for ja, k, fmt in ROWS:
        md.append(f"| {ja} | " + " | ".join("／".join(format(res[s][m][k], fmt) for s in seeds) for m, _ in names) + " |")
    b = {m: _avg(res, m, "score_day") for m, _ in names}
    md += ["", "点数（日）の差（3つの暦の平均。−が良くなった分）:", ""]
    steps = [("baseline", "daily1", "今までどおり → 1日1回"), ("daily1", "daily1_notify", "1日1回 → ＋通知（決まった動き）"),
             ("daily1_notify", "homeos", "＋通知 → Home OS（計算し直す）"), ("daily1", "homeos", "1日1回 → Home OS"),
             ("homeos", "god", "Home OS → 神さま（本当の未来を知っていたら）")]
    for a, c, ja in steps:
        if a in b and c in b:
            md.append(f"- {ja}: {b[c] - b[a]:+,.0f}点／日（1年で {round((b[c] - b[a]) * 365):+,} 点。1点＝1円）")
    if "god" in b:
        tot = b["baseline"] - b["god"]
        if tot > 0:
            md.append(f"- 今までどおりから神さままでの伸びしろのうち、1日1回で {(b['baseline'] - b['daily1']) / tot:.0%}、"
                      f"＋通知で {(b['baseline'] - b['daily1_notify']) / tot:.0%}、Home OS で {(b['baseline'] - b['homeos']) / tot:.0%} を取れた。")
    # 場面ごと
    gk = [g for g, _, _ in GROUPS if f"daily1+{g}" in res[seeds[0]]]
    if gk:
        md += ["", "## どの場面で差が出るか", "",
               "「1日1回」に、場面の種類を1つだけ足して、その場面だけ変化のたびに計算し直させた。点数（日）の差は「1日1回」と比べたもの（−が良くなった分）。", "",
               "| 計算し直す場面 | 1年に起きた回数 | 点数（日）の差 | うち 電気代（月） | 食費（月） | 食品ロス（人・日） | 濡れた日（年） |",
               "|---|--:|--:|--:|--:|--:|--:|"]
        for g, kinds, ja in GROUPS:
            key = f"daily1+{g}"
            if key not in res[seeds[0]]:
                continue
            cnt = "／".join(str(sum(1 for e in res[s]["homeos"]["log"] if e["scene"] in kinds)) for s in seeds)
            d = lambda k, f: "／".join(format(res[s][key][k] - res[s]["daily1"][k], f) for s in seeds)
            md.append(f"| {ja} | {cnt} | {d('score_day', '+,.0f')} | {d('elec_yen_month', '+,.0f')} | {d('food_yen_month', '+,.0f')} "
                      f"| {d('loss_g_person_day', '+.1f')} | {d('wet_days', '+.0f')} |")
        md += ["", "決まった動き（1日1回＋通知）を場面ごとに見ると、Home OS がその場面で何を選んだか:", "",
               "| 場面 | 決まった動き | Home OS がそれと同じ動きを選んだ割合 | Home OS がいちばん多く選んだもの |", "|---|---|--:|---|"]
        for kind, rule in RULE_JA.items():
            hs = [e for s in seeds for e in res[s]["homeos"]["log"] if e["scene"] == kind]
            if not hs:
                continue
            rk = RULES[kind]
            same = sum(1 for e in hs if e["action"] == next((k for k in rk if k in e["options"].split("|")), "keep"))
            top = max({e["label"] for e in hs}, key=lambda l: sum(1 for e in hs if e["label"] == l))
            ntop = sum(1 for e in hs if e["label"] == top)
            md.append(f"| {TITLES[kind]} | {rule} | {same / len(hs):.0%}（{same}/{len(hs)}） | {top}（{ntop / len(hs):.0%}） |")
    if gk and "god" in b:
        md += ["", "## 読み方", ""] + _reading(res, b, seeds)
    md += ["", "## 計算の重さ（参考）", "",
           "| | " + " | ".join(n for _, n in names) + " |", "|---|" + "--:|" * len(names),
           "| エンジンを呼んだ回数（年） | " + " | ".join("／".join(str(sum(1 for e in res[s][m]['log'] if e['how'] in ('engine', 'morning_next')))
                                                    for s in seeds) for m, _ in names) + " |",
           "| 1年を回した秒（PC） | " + " | ".join("／".join(f"{res[s][m]['sec']:.0f}" for s in seeds) for m, _ in names) + " |"]
    (out / "compare_modes.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    rows = []
    for s in seeds:
        for m, r in res[s].items():
            rows.append({"seed": s, "mode": m, **{k: r[k] for _, k, _ in ROWS}, "sec": r["sec"],
                         "engine_calls": sum(1 for e in r["log"] if e["how"] in ("engine", "morning_next"))})
    write_csv(out / "compare_modes.csv", rows)
    return md


def _reading(res, b, seeds):
    g = {k: sum(res[s][f"daily1+{k}"]["score_day"] - res[s]["daily1"]["score_day"] for s in seeds) / len(seeds)
         for k, _, _ in GROUPS}
    tot = b["baseline"] - b["god"]
    live = b["daily1"] - b["homeos"]
    share = lambda x: f"{x / tot:.0%}"
    hs = [e for s in seeds for e in res[s]["homeos"]["log"]]
    late = [e for e in hs if e["scene"] == "late"]
    bento = sum(1 for e in late if e["action"] == "bento") / max(1, len(late))
    calls = lambda m: sum(sum(1 for e in res[s][m]["log"] if e["how"] in ("engine", "morning_next")) for s in seeds) / len(seeds)
    wet = lambda m: sum(res[s][m]["wet_days"] for s in seeds) / len(seeds)
    return [
        f"- **得の大きな部分は、朝1回の計算で取れる**（今までどおり→神さまの伸びしろの {share(b['baseline'] - b['daily1'])}）。"
        "今日の段取り（蓄電池）は朝の予報で決まり、夜の特売の買いすぎや朝の冷蔵庫の傷みは、次の朝に決めても間に合うことが多い。"
        f"食材の場面を変化のたびに計算し直しても、1日 {g['food']:+.0f}点しか変わらない。**特売・傷みは朝の計算で足りる。**",
        f"- **変化のたびに計算し直す価値は、ほとんど「帰りが遅い」連絡から出る**（1日 {g['late']:+.0f}点、伸びしろの {share(-g['late'])}）。"
        "連絡は夕方に来て、夕食までの1〜2時間で決めないと間に合わない。次の朝では遅い。",
        f"- 雨は、洗濯物が濡れる日を年0〜2日減らす（1日1回 {wet('daily1'):.1f}日 → Home OS {wet('homeos'):.1f}日）が、点数では小さい（1日 {g['rain']:+.0f}点）。"
        "平日の昼は家に誰もいないことが多く、取れる手が限られるため。子の発熱（1日 {0:+.0f}点）と蓄電池（{1:+.0f}点）も小さい。".format(g["fever"], g["battery"]),
        f"- **知らせが届くだけで、決まった動きをすると、1日1回より悪くなった**（1日 {b['daily1_notify'] - b['daily1']:+.0f}点）。"
        f"決まった動きは、Home OS がその場で選んだものと 1〜2割しか一致しない。例えばパパが遅いとき、決まった動きの「3人分だけ作る」より、"
        f"Home OS は「4人分作って、パパの分を明日のママの弁当にする」を {bento:.0%} 選んだ。"
        "また、決まった動きの家は特売・傷みもその場で決まった動き（半分冷凍・全部冷凍）をするので、朝の計算で選ぶ分の得もなくなる。"
        "**知らせ（Eventstream）だけでは得にならず、知らせのたびに計算し直して初めて得になる。**",
        f"- 1日1回 → Home OS は 1日 {-live:+.0f}点（1年で約{round(live * 365, -3):,.0f}円ぶん）。神さまとの差は 1日 {b['homeos'] - b['god']:.0f}点で、"
        f"Home OS は伸びしろの {share(b['baseline'] - b['homeos'])} を取れている。",
        f"- エンジンを呼ぶ回数は、1日1回が年 約{calls('daily1'):.0f}回、Home OS が 約{calls('homeos'):.0f}回。"
        "変化のたびに計算し直しても、増えるのは年に数十回（週に1〜2回）で、1回は1秒もかからない。",
        "- 注意: 差は仮想の家のシミュレーションの中の数字。決まった動きは指揮の例に合わせて1通りに決めたもの（RULE_JA）で、"
        "もっと賢い決まりを作れば＋通知の点数は良くなりうる。神さまは「同じ行動の中から選ぶ」上限で、行動の種類を増やした上限ではない。",
    ]


def main(argv=None):
    ap = argparse.ArgumentParser(description="変化のたびに計算し直す価値（1日1回／＋通知／Home OS／神さま）")
    ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    ap.add_argument("--no-groups", action="store_true", help="場面を1つずつ足した回し方を省く")
    ap.add_argument("--no-god", action="store_true")
    ap.add_argument("--table-only", action="store_true", help="前回の結果（一時フォルダに置いたもの）から表だけ作り直す")
    a = ap.parse_args(argv)
    out = Path(__file__).resolve().parents[1] / "out"
    import pickle
    import tempfile
    pk = Path(tempfile.gettempdir()) / "homeos_compare_modes.pkl"   # 表だけ作り直す用（リポジトリに置かない）
    if a.table_only:
        res = pickle.loads(pk.read_bytes())
    else:
        res = run_all(a.seeds, groups=not a.no_groups, god=not a.no_god)
        pk.write_bytes(pickle.dumps(res))
    print("\n".join(write_md(res, out)))


if __name__ == "__main__":
    main()

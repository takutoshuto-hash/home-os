"""月末の着地見込み: このままだと、今月の食費・電気代・食品ロスは、理想に対してどこに着地するか。

毎朝（5時の予報のあと）に、今日から月末までの「ありえる残りの月」を何通りか作り、同じ月を2つの動き方で走らせる。
  keep   … 今日から先、勧めなしで今までどおりに暮らす
  homeos … 今日から先も、場面のたびに Home OS の勧めに従う（試し走りの中でも、場面ごとにエンジンを呼ぶ）

使うのは見えていることだけ: 今日までの実績、家の今の状態（冷蔵庫は表示の期限と見た目）、今日の予報、統計から作った家族の予定と天気の出やすさ。
明日から先の天気・予定・出来事は、家族の設定（統計と推測）から毎回作り直す。本当の暦は見ない。

  rows = landing(h)        # h は朝5時を過ぎた House。理想3つ分の行（列の意味は README「月末の着地見込みの列」）
  python -m homeos.landing --date 2026-06-10 --seed 1
"""
from __future__ import annotations

import argparse
import datetime as dt
import functools
import json
import random
import time
from collections import defaultdict
from pathlib import Path

from .config import load_household
from .engine import FutureWorld, _blind_lots, _kind_of, _sample_weather_from_fc, recommend
from .house import House, days_in_month
from .scenes import Watcher
from .world import DAY_AHEAD, FC_TIMES, World, hm, latest_forecast, make_forecast

REF = Path(__file__).resolve().parent / "landing_ref.json"
METRICS = {"food_yen": ("食費", "円"), "elec_yen": ("電気代", "円"), "loss_g_person_day": ("食品ロス", "g（1人1日）")}
COLS = ["household", "date", "day", "minute", "month", "days_left", "metric", "metric_ja", "unit", "so_far", "ideal",
        "keep_low", "keep_mid", "keep_high", "homeos_low", "homeos_mid", "homeos_high", "diff_mid",
        "keep_over", "homeos_over", "status", "action1", "action1_effect", "action2", "action2_effect", "message",
        "futures", "compute_s"]
# 勧めを家族に言うときの言葉（場面の種類と行動の鍵 → 言い方）
WORDS = {
    ("food_sale", "both"): "特売で買いすぎた分は半分冷凍し、次の買い物を減らす", ("food_sale", "plan_next"): "特売で買いすぎた分は半分冷凍し、次の買い物を減らす",
    ("food_sale", "freeze_half"): "特売で買いすぎた分は半分冷凍し、次の買い物を減らす", ("food_spoil", "freeze"): "傷みかけた食材は早めに冷凍する",
    ("food_spoil", "use_tonight"): "傷みかけた食材を今夜先に使う", ("late", "bento"): "パパの夕食がいらない日は、その分を翌日の弁当にする",
    ("late", "three"): "パパの夕食がいらない日は3人分だけ作る", ("late_mama", "late_cook"): "ママが遅い日も、惣菜を買わずに手早く作る",
    ("late_mama", "papa_cook"): "ママが遅い日は、パパが早く帰って作る", ("fever", "stock"): "発熱の日は、冷蔵庫の在庫で作る",
    ("fever", "netsuper"): "発熱の日は、ネットスーパーで頼む", ("fever", "husband_shop"): "発熱の日は、パパにリストを送って買ってきてもらう",
    ("daily", "no_night"): "夜は蓄電池を使わず、次の日の夕方に回す", ("daily", "evening"): "蓄電池は夕方だけに使う",
    ("battery", "night_need"): "曇りの前の夜に、安い電気で足りない分をためる", ("battery", "night_full"): "曇りの前の夜に、蓄電池を満タンにする",
    ("battery", "all"): "曇りの前の夜にためて、食洗機も夜に回す", ("drink", "freeze"): "飲み会の日は、使う予定だった肉を冷凍する",
    ("drink", "tomorrow"): "飲み会の次の日は、残った材料で作る", ("drink", "plan_next"): "飲み会のあとの買い物を、在庫を見て減らす",
    ("guests", "list"): "来客の日は、在庫を見て足りない分だけ買う", ("guests", "netsuper"): "来客の日は、ネットスーパーで足す",
    ("guests", "quick"): "来客の日は、惣菜やお寿司ですませる", ("cook", "cook"): "帰りの早い日は、冷蔵庫のもので簡単に作る",
    ("cook", "buy"): "足りない材料を1つだけ買って、簡単に作る", ("wet", "dryer_only"): "少し濡れただけの洗濯物は、乾燥機だけかける",
}
RAIN_JA = "雨の前に洗濯物を取り込む"


# ---------------------------------------------------------------- 理想（今月の分）
@functools.lru_cache(maxsize=1)
def ref():
    return json.loads(REF.read_text(encoding="utf-8"))


def make_ref(seeds=range(101, 109)):
    """電気代の季節の形。提案なしの1年を、評価に使わない暦（seed 101〜108）で回した月ごとの平均。"""
    out = {}
    for hh in ("family", "single", "elderly"):
        cfg = load_household(hh)
        m = defaultdict(list)
        for s in seeds:
            h = House(cfg, World.generate(cfg, seed=s), "baseline")
            h.run_until(365, 0)
            e = defaultdict(float)
            for r in h.day_rows:
                e[int(r["date"][5:7])] += r["elec_yen"]
            for k, v in e.items():
                m[k].append(v)
        out[hh] = [round(sum(m[k]) / len(m[k])) for k in range(1, 13)]
    REF.write_text(json.dumps({"_note": "提案なしの電気代（月・円）。暦 seed 101〜108 の平均（landing.make_ref）。電気代の理想を季節に合わせるために使う",
                               "elec_month_yen": out}, ensure_ascii=False, indent=1), encoding="utf-8")
    ref.cache_clear()


def ideal_month(cfg, date) -> dict:
    """今月の理想。電気代は、年の平均の理想に、ふだんの季節の上がり下がりを足す（冬に年平均と比べても意味がないため）。"""
    i, dim = cfg.ideal, days_in_month(date)
    shape = ref()["elec_month_yen"].get(cfg.get("household", "family")) or ref()["elec_month_yen"]["family"]
    mean = sum(shape) / 12
    year = i.get("elec_month_yen") or mean * (1 - i.elec_cut)
    return {"food_yen": i.food_month_yen * 12 / 365 * dim, "elec_yen": shape[date.month - 1] + year - mean,
            "loss_g_person_day": i.loss_g_person_day}


# ---------------------------------------------------------------- 今月のこれまで
def _loss(r):
    return r["loss_direct_g"] + r["loss_leftover_g"] + r["loss_plate_g"]


def month_to_date(h) -> dict:
    """今月のこれまでの合計（今日の分も入れる）。Fabric の写しには day_rows がないので、同じ形の辞書を外から渡せる。"""
    rows = [r for r in h.day_rows if r["date"][:7] == h.wd.date.isoformat()[:7]] + [h.met]
    return {"food_yen": sum(r["food_yen"] for r in rows), "elec_yen": sum(r["elec_yen"] for r in rows), "loss_g": sum(map(_loss, rows))}


# ---------------------------------------------------------------- ありえる残りの月
def sample_month(h, rng, ndays) -> FutureWorld:
    """今日から ndays 日分。今日の天気は見えている予報から、明日からは家族の設定の統計から作る。"""
    cfg, truth = h.cfg, h.world.day(h.d)
    w = World.generate(cfg, seed=rng.getrandbits(40), start=truth.date, ndays=ndays)
    days = {}
    for k, t in enumerate(w.days):
        t.d = h.d + k
        days[t.d] = t
    t = days[h.d]
    fc = latest_forecast(truth, h.m)
    t.cloud, t.rain = _sample_weather_from_fc(rng, fc, None, keep_until_h=h.m // 60, truth=truth)
    t.kind, t.surprise, t.false_alarm = _kind_of(t.cloud, t.rain), None, None
    t.fc = {DAY_AHEAD: fc, 300: fc}
    for ft in FC_TIMES[1:]:
        t.fc[ft] = fc if ft <= h.m else make_forecast(t, ft, rng)
    if truth.fever and truth.fever["first"] is False:      # 昨日からの発熱は分かっている
        t.fever = truth.fever
    # 今日の帰りが遅い・急な連絡は、朝にはまだ分からない（作ったものをそのまま使う）
    return FutureWorld(days)


def _walk(h, fw, end, follow, inner, gains):
    """写した家を、月末まで走らせる。follow なら場面ごとにエンジンの勧めに従う。"""
    x = h.clone(fw, dt=5, noise=False)
    x.auto_wet = False
    _blind_lots(x, h.d)
    x._presence()
    if not follow:
        x.wet_choice = x.cook_choice = False
        x.run_until(end, 0)
        return x
    watcher = Watcher(h.cfg, daily=h.cfg.energy.battery_kwh > 0)
    while x.d < end:
        x.step()
        if not x.obs:
            continue
        obs, x.obs = x.obs, []
        for sc in watcher.detect(x, obs):
            rec = recommend(x, sc, n=inner, seed=1)
            act = next(a for a in sc.actions if a.key == rec["chosen"])
            act.apply(x)
            x._presence()
            if rec["changed"]:
                dl = next(o for o in rec["options"] if o["key"] == rec["chosen"])["delta"]
                g = gains[(sc.kind, act.key.split(":")[0])]
                g["n"] += 1
                for k in ("food_yen", "elec_yen", "loss_g"):
                    g[k] += dl[k]
    return x


def _q(xs, q):
    xs = sorted(xs)
    p = q * (len(xs) - 1)
    i = int(p)
    return xs[i] + (xs[min(i + 1, len(xs) - 1)] - xs[i]) * (p - i)


def landing(h, mtd: dict | None = None, futures: int = 10, inner: int = 3, seed: int = 0,
            follow: bool = True) -> list[dict]:
    """今月の着地見込み（食費・電気代・食品ロスの3行）。家 h は変えない。mtd は今月のこれまで（なければ h から数える）。
    futures=残りの月を何通り作るか、inner=試し走りの中の勧めで試す未来の数。follow=False なら「今までどおり」だけ（速い）。"""
    t0 = time.perf_counter()
    cfg, date = h.cfg, h.wd.date
    dim = days_in_month(date)
    end = h.d + dim - date.day + 1
    mtd = mtd or month_to_date(h)
    ideal = ideal_month(cfg, date)
    rng = random.Random(seed * 7919 + h.d * 1440 + h.m)
    res = {"keep": [], "homeos": []}
    gains = defaultdict(lambda: defaultdict(float))
    for _ in range(futures):
        fw = sample_month(h, rng, end - h.d)
        for who in res if follow else ("keep",):                                  # 同じ月を2つの動き方で（差を公平に比べる）
            t = _walk(h, fw, end, who == "homeos", inner, gains).tot
            res[who].append({"food_yen": mtd["food_yen"] + t["food_yen"], "elec_yen": mtd["elec_yen"] + t["elec_yen"],
                             "loss_g_person_day": (mtd["loss_g"] + _loss(t)) / dim / cfg.ideal.persons})
    if not follow:
        res["homeos"] = res["keep"]
    sec = round(time.perf_counter() - t0, 2)
    rows = []
    for m, (ja, unit) in METRICS.items():
        k, o = [r[m] for r in res["keep"]], [r[m] for r in res["homeos"]]
        nd = 1 if m == "loss_g_person_day" else 0
        r = {"household": cfg.get("household", "family"), "date": date.isoformat(), "day": h.d, "minute": h.m,
             "month": date.isoformat()[:7], "days_left": end - h.d, "metric": m, "metric_ja": ja, "unit": unit,
             "so_far": mtd[m] if m in mtd else mtd["loss_g"] / max(1, date.day) / cfg.ideal.persons, "ideal": ideal[m],
             **{f"{w}_{n}": _q(v, q) for w, v in (("keep", k), ("homeos", o)) for n, q in (("low", .1), ("mid", .5), ("high", .9))},
             "diff_mid": sum(b - a for a, b in zip(k, o)) / futures}
        for c in ("so_far", "ideal", "keep_low", "keep_mid", "keep_high", "homeos_low", "homeos_mid", "homeos_high", "diff_mid"):
            r[c] = round(r[c], nd) if nd else round(r[c])
        r["keep_over"] = round(sum(x > ideal[m] for x in k) / futures, 2)
        r["homeos_over"] = round(sum(x > ideal[m] for x in o) / futures, 2)
        r["status"] = ("届く" if r["keep_mid"] <= r["ideal"] else "勧めに従えば届く" if r["homeos_mid"] <= r["ideal"] else "届かない")
        tops = _top(gains, "loss_g" if m == "loss_g_person_day" else m, r["diff_mid"])
        for i in (0, 1):
            r[f"action{i + 1}"], r[f"action{i + 1}_effect"] = tops[i] if i < len(tops) else ("", "")
        r["message"] = _message(r)
        r.update(futures=futures, compute_s=sec)
        rows.append({c: r[c] for c in COLS})
    return rows


def _top(gains, key, diff):
    """差にいちばん効いた行動。場面ごとの見込みの差を足し、合計が2つの月の差に合うように割り振る（目安）。"""
    g = [(k, v[key]) for k, v in gains.items() if v[key] < 0]
    tot = sum(x for _, x in g)
    if diff >= 0 or not g:
        return []
    merged = defaultdict(float)
    for (kind, act), x in g:
        merged[WORDS.get((kind, act), RAIN_JA if kind == "rain" else "")] += x / tot * diff
    out = sorted(((w, round(x, 1 if key == "loss_g" else 0)) for w, x in merged.items() if w), key=lambda t: t[1])
    return [t for t in out if t[1] <= 0.15 * diff][:2]


def _fmt(m, x):
    return f"{x:.0f}g" if m == "loss_g_person_day" else f"{round(x, -2 if m == 'food_yen' else -1):,.0f}円"


def _message(r):
    m, ja = r["metric"], r["metric_ja"]
    over = r["keep_mid"] - r["ideal"]
    head = (f"このままだと今月の{ja}は{_fmt(m, r['keep_mid'])}（{_fmt(m, r['keep_low'])}〜{_fmt(m, r['keep_high'])}）で、"
            f"理想の{_fmt(m, r['ideal'])}を{_fmt(m, abs(over))}{'超える' if over > 0 else '下回る'}見込み。")
    acts = "".join(f"「{a}」" for a in (r["action1"], r["action2"]) if a)
    if r["diff_mid"] > -(1 if m == "loss_g_person_day" else 50):
        return head + ("勧めに従ってもほとんど変わらず、届かない。" if over > 0 else "勧めに従ってもほとんど変わらない。")
    tail = f"{acts + 'を続けると' if acts else '勧めに従うと'}、{_fmt(m, r['homeos_mid'])}になる見込み"
    return head + tail + {"届く": "。", "勧めに従えば届く": "で、理想に収まる。", "届かない": "。それでも理想には届かない。"}[r["status"]]


def main(argv=None):
    ap = argparse.ArgumentParser(description="月末の着地見込みを1日分出す")
    ap.add_argument("--date", type=dt.date.fromisoformat, default=dt.date(2026, 6, 10))
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--household", default="family")
    ap.add_argument("--futures", type=int, default=10)
    ap.add_argument("--inner", type=int, default=3)
    ap.add_argument("--make-ref", action="store_true", help="電気代の季節の形（landing_ref.json）を作り直す")
    a = ap.parse_args(argv)
    if a.make_ref:
        make_ref()
    cfg = load_household(a.household)
    w = World.generate(cfg, seed=a.seed)
    h = House(cfg, w, "homeos")
    d = (a.date - w.day(0).date).days
    h.run_until(d, 305)
    for r in landing(h, futures=a.futures, inner=a.inner):
        print(json.dumps(r, ensure_ascii=False))


if __name__ == "__main__":
    main()

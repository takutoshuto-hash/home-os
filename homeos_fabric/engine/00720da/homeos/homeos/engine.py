"""エンジン: 場面が起きたら、行動ごとに「ありえる未来」を何通りも走らせ、
「このままだと」と「こうすると」を並べる。

「自作自演」にしないための分け方:
- エンジンが見るのは、見えていること（予報・連絡・冷蔵庫の表示の期限と見た目・家の今の状態）だけ。
- 本当の天気・本当の帰宅時刻・本当の日持ちは使わない。未来はそこから作り直す（sample_future）。
- 未来の作り方は家の本当の世界の作り方とずらしてある（雨は予報の確率どおりに引く、帰宅は分布から引く等）。
- 行動どうしは同じ未来の束で比べる（公平に比べるため）。
"""
from __future__ import annotations

import random
import time

from .house import CATS, score_of
from .scenes import CAT_JA, Scene
from .world import (DAY_AHEAD, FC_TIMES, DayTruth, _day_kind_probs, _gen_weather, clip, hm, latest_forecast,
                    make_forecast, pick_bin, pick_key)

METRICS = ("elec_yen", "food_yen", "chore_min", "shopping_min", "loss_g", "pref_yen", "score",
           "wet", "dryer_used", "quick_dinners", "handmade_dinners", "buy_evening_kwh", "grid_charge_kwh",
           "loss_leftover_g", "loss_direct_g", "today_quick", "today_wet")


class FutureWorld:
    """エンジンの中だけで使う「ありえる未来」。"""

    def __init__(self, days: dict):
        self.days = days

    def day(self, d):
        return self.days[d]

    def __len__(self):
        return max(self.days) + 1


def _cond_bin(rng, bins, after):
    """分布から、after より後の時刻を引く。"""
    cut = [(max(lo, after), hi, p * (hi - max(lo, after)) / (hi - lo)) for lo, hi, p in bins if hi > after]
    if not cut:
        return after + 30
    return pick_bin(rng, cut)


def _kind_of(cloud, rain):
    """1日の雲と雨から天気の種類を決める（暦の作り方と同じ区切り: 雨は3時間以上・晴れは雲が少ない）。"""
    return "rain" if sum(rain) >= 3 else ("sunny" if sum(cloud) / 24 < 0.4 else "cloudy")


def _sample_weather_from_fc(rng, fc, kind_hint, keep_until_h=-1, truth=None):
    """予報の確率どおりに雨を引く（どの時間も同じ乱数でしきい値を切る＝まとまった雨になる）。"""
    u = rng.random()
    shift = rng.gauss(0, 0.1)
    cloud, rain = [0.0] * 24, [False] * 24
    # 仮想の予報（virtual_fc）: 「雨」と言っていない時間の外れは、一日中の雨でなく、3〜8時間のかたまりで起こす
    st, ln = (rng.randint(0, 23), rng.randint(3, 8)) if fc.get("virtual") else (0, 24)
    for h in range(24):
        if truth is not None and h <= keep_until_h:
            cloud[h], rain[h] = truth.cloud[h], truth.rain[h]     # もう観測した時間
            continue
        r = fc["rain_p"][h] > u and (fc["rain_p"][h] >= 0.2 or st <= h < st + ln)
        rain[h] = r
        cloud[h] = max(0.9, clip(fc["cloud"][h] + shift)) if r else clip(fc["cloud"][h] + shift)
    return cloud, rain


def sample_future(h, rng, horizon_days: int) -> FutureWorld:
    """家の今の状態と見えていることから、ありえる未来を1つ作る。"""
    cfg = h.cfg
    d, m = h.d, h.m
    truth_today = h.world.day(d)
    days = {}
    # ---- 今日
    t = truth_today.copy()
    fc = latest_forecast(truth_today, m)
    t.cloud, t.rain = _sample_weather_from_fc(rng, fc, None, keep_until_h=m // 60, truth=truth_today)
    t.kind = _kind_of(t.cloud, t.rain)        # 本当の天気の種類は見ない。見えている予報から引いた今日の天気で決める
    t.surprise, t.false_alarm = None, None
    t.fc = {DAY_AHEAD: fc, 300: fc}
    if t.workday and truth_today.husband_return is None:
        pass                                   # 夫のいない家（独身）
    elif t.workday:
        # 夫: 帰っていればそのまま。連絡があれば「遅い」と分かっている。なければ分布から
        if m >= truth_today.husband_return and h.home("husband", m):
            pass
        elif truth_today.late_notice is not None and truth_today.late_notice <= m:
            t.husband_return = _cond_bin(rng, cfg.people.husband.return_bins, max(m, cfg.late.eats_out_if_after))
            t.husband_eats_out = truth_today.husband_eats_out
        else:
            t.husband_return = _cond_bin(rng, cfg.people.husband.return_bins, m)
            p_out = cfg.late.eats_out_p * (1 if m < cfg.late.notice_from else 1 - cfg.late.notice_p)
            t.husband_eats_out = t.husband_return >= cfg.late.eats_out_if_after and rng.random() < p_out
        t.late_notice = None
    if t.workday:
        heading = h.cook_choice and "heading" in h.done           # 独身:「今から帰る」の連絡が来ていれば、着く時刻は分かっている
        if not heading and not (m >= truth_today.wife_return and h.home("wife", m)):
            known_late = truth_today.wife_late_notice is not None and truth_today.wife_late_notice <= m
            t.wife_return = _cond_bin(rng, cfg.people.wife.return_bins,
                                      max(m, cfg.late_mama.if_after) if known_late else m)
        t.wife_late_notice = None
        fv = truth_today.fever
        if fv and not (fv["first"] is False or (fv["call"] is not None and fv["call"] <= m)):
            t.fever = None                         # まだ呼び出しが来ていない発熱は見えない
    t.spoil = None
    t.sale = _sample_sale(cfg, rng) if "shop" not in h.done else None
    t.leftover_eaten = rng.random() < 0.5
    _sample_today_plans(cfg, rng, t, truth_today, m)
    if h.room:                                 # 犬のいる家: 気温は予報に誤差を足したもの（もう過ぎた時間は観測）
        off = rng.gauss(0, 1.2)
        t.temp = [truth_today.temp[x] if x <= m // 60 else fc["temp"][x] + off for x in range(24)]
    days[d] = t
    # ---- 明日から
    prev_kind = t.kind                         # 明日の「続きやすさ」も、引いた今日の天気から
    prev_fever = t.fever
    for k in range(1, horizon_days + 1):
        dd = d + k
        base = h.world.day(dd) if dd < len(h.world) else None
        date = base.date if base else truth_today.date
        month, weekday = (base.month, base.weekday) if base else (truth_today.month, (truth_today.weekday + k) % 7)
        workday = weekday < 5 and cfg.get("works", True)
        if k == 1 and m >= 1020 and base is not None:
            fc1 = base.fc[DAY_AHEAD]                # 前日17時の「明日の予報」は見えている
            cloud, rain = _sample_weather_from_fc(rng, fc1, None)
            kind = _kind_of(cloud, rain)
        else:
            if rng.random() < cfg.weather.persistence:
                kind = prev_kind
            else:
                kind = pick_key(rng, _day_kind_probs(cfg, month))
            cloud, rain = _gen_weather(rng, kind)
        prev_kind = kind
        hr = pick_bin(rng, cfg.people.husband.return_bins) if workday and "husband" in cfg.people else None
        eo = bool(workday and hr is not None and hr >= cfg.late.eats_out_if_after and rng.random() < cfg.late.eats_out_p)
        fever = None
        if workday and prev_fever and prev_fever.get("first") and rng.random() < cfg.fever.second_day_p:
            fever = {"child": prev_fever["child"], "call": None, "carer": prev_fever["carer"], "first": False}
        prev_fever = fever
        sp = cfg.spoil
        spoil = None
        if rng.random() < sp.per_month / 30.4:
            spoil = (pick_key(rng, sp.cat_p), rng.randint(*sp.shift_days))
        nd = DayTruth(d=dd, date=date, month=month, weekday=weekday, workday=workday, kind=kind,
                      cloud=cloud, rain=rain, surprise=None, false_alarm=None, fc={},
                      husband_return=hr, husband_eats_out=eo, late_notice=None,
                      wife_return=pick_bin(rng, cfg.people.wife.return_bins) if workday else None,
                      fever=fever, spoil=spoil, sale=_sample_sale(cfg, rng),
                      leftover_eaten=rng.random() < 0.5, seed=rng.getrandbits(32))
        _sample_day_plans(cfg, rng, nd)
        fr = random.Random(nd.seed)
        nd.fc[DAY_AHEAD] = make_forecast(nd, DAY_AHEAD, fr)
        nd.fc[300] = make_forecast(nd, 300, fr)
        if h.room:                             # 明日から先は、今日の予報と同じくらいの気温とみなす
            off = rng.gauss(0, 2.0)
            nd.temp = [x + off for x in fc["temp"]]
        days[dd] = nd
    return FutureWorld(days)


def _sample_today_plans(cfg, rng, t, truth, m):
    """独身の飲み会・老夫婦の来客（今日）。連絡が来ていれば分かっている。来ていなければ、残りの時間の分の確率で引く。"""
    dr, gu = cfg.get("drink"), cfg.get("guests")
    if dr:
        if truth.drink is not None and truth.drink <= m:
            t.wife_return = max(t.wife_return, _cond_bin(rng, [[dr.return_from, dr.return_to, 1.0]], m))
        else:
            t.drink = None
            left = clip((dr.notice_to - m) / (dr.notice_to - dr.notice_from))
            if t.workday and rng.random() < dr.p_workday * left:
                t.drink = max(m, rng.randint(dr.notice_from // 5, dr.notice_to // 5) * 5)
                t.wife_return = max(t.wife_return, rng.randint(dr.return_from // 5, dr.return_to // 5) * 5)
    if gu:
        if not (truth.guests and truth.guests[0] <= m):
            t.guests = None
            left = clip((gu.notice_to - m) / (gu.notice_to - gu.notice_from))
            if rng.random() < gu.p_day * left:
                t.guests = (max(m, rng.randint(gu.notice_from // 5, gu.notice_to // 5) * 5), rng.randint(*gu.persons))


def _sample_day_plans(cfg, rng, nd):
    """明日から先の、独身の飲み会・老夫婦の来客（家族の設定にないときは何もしない）。"""
    dr, gu = cfg.get("drink"), cfg.get("guests")
    if dr and nd.workday and rng.random() < dr.p_workday:
        nd.drink = rng.randint(dr.notice_from // 5, dr.notice_to // 5) * 5
        nd.wife_return = max(nd.wife_return, rng.randint(dr.return_from // 5, dr.return_to // 5) * 5)
    if gu and rng.random() < gu.p_day:
        nd.guests = (rng.randint(gu.notice_from // 5, gu.notice_to // 5) * 5, rng.randint(*gu.persons))


def _sample_sale(cfg, rng):
    if rng.random() < cfg.sale.p_trip:
        return (pick_key(rng, cfg.sale.cat_p), rng.randint(cfg.sale.grams[0] // 50, cfg.sale.grams[1] // 50) * 50,
                round(rng.uniform(*cfg.sale.discount), 2))
    return None


def _blind_lots(h2, d):
    """試し走りの家の食材を「見えている」ものに直す（本当の日持ちは知らない）。"""
    for l in h2.inv:
        if l.seen and not l.frozen:
            l.true = min(l.label, d + 1)            # 傷みかけているのは見て分かる
        else:
            l.true = l.label


def fly(x, end, dt):
    """試し走りを end まで動かす。はじめの1時間は本当の家と同じ5分きざみ（粗いきざみだと、降り出してすぐ取り込んでも濡れたことになる）。"""
    x.done |= {("fc", t) for t in FC_TIMES}              # 予報の知らせは要らない
    if x.m < 1380:
        x.dt = 5
        x.run_until(x.d, x.m + 60)
    x.dt = dt
    x.run_until(*end)


# ---------------------------------------------------------------- 比べる
def simulate(h, scene: Scene, futures, horizon_days, dt):
    end = (h.d + horizon_days, 0)
    res = {}
    for a in scene.actions:
        rows = []
        for fw in futures:
            h2 = h.clone(fw, dt=dt, noise=False)
            _blind_lots(h2, h.d)
            a.apply(h2)
            h2._presence()
            fly(h2, end, dt)
            t = h2.partial_into_tot()
            t["loss_g"] = t["loss_direct_g"] + t["loss_leftover_g"]
            t["score"] = score_of(h.cfg, t)
            first = h2.day_rows[0] if h2.day_rows else h2.met     # 今日の分（今夜の夕食・今日の洗濯）
            t["today_quick"] = 1 if first["dinner"] == "quick" else 0
            t["today_wet"] = first["wet"]
            t["period"] = period_of(h.cfg, h2)
            rows.append(t)
        res[a.key] = rows
    return res


PERIOD = ("elec_yen", "food_yen", "chore_min", "shopping_min", "loss_g", "pref_yen", "score")


def period_of(cfg, h2):
    """期間の合計（どの日も1回だけ数える）。見込みと実際を比べる記録（ledger.py）に使う。"""
    t = h2.period_total()
    t["loss_g"] = t["loss_direct_g"] + t["loss_leftover_g"]
    t["score"] = score_of(cfg, t)
    return {k: t[k] for k in PERIOD}


def _summ(rows):
    n = len(rows)
    out = {k: sum(r[k] for r in rows) / n for k in METRICS}
    sc = sorted(r["score"] for r in rows)
    out["p10"] = sc[int(n * 0.1)]
    out["p90"] = sc[min(n - 1, int(n * 0.9))]
    sc = sorted(r["period"]["score"] for r in rows)
    out["period"] = {**{k: round(sum(r["period"][k] for r in rows) / n, 1) for k in PERIOD},
                     "score_low": round(sc[int(n * 0.1)], 1), "score_high": round(sc[min(n - 1, int(n * 0.9))], 1)}
    return out


def ideal_per_day(cfg):
    i = cfg.ideal
    if i.get("elec_month_yen"):                # 独身・老夫婦は理想の電気代を金額で決めている
        elec = i.elec_month_yen * 12 / 365
    else:
        elec = (i.elec_month_yen_baseline or 3700) * (1 - i.elec_cut) * 12 / 365
    return {"elec_yen": elec,
            "food_yen": i.food_month_yen * 12 / 365,
            "chore_min": i.chore_min_day,
            "loss_g": i.loss_g_person_day * i.persons}


def recommend(h, scene: Scene, n: int | None = None, seed: int = 0) -> dict:
    """場面について、行動ごとの未来を比べて返す。"""
    cfg = h.cfg
    n = n or cfg.engine.futures
    H = (cfg.engine.food_horizon_days if scene.kind.startswith("food") or scene.kind in ("drink", "guests", "cook")
         else cfg.engine.daily_horizon_days if scene.kind in ("daily", "dog") else cfg.engine.horizon_days)
    t0 = time.perf_counter()
    rng = random.Random(seed * 7919 + h.d * 1440 + h.m)
    futures = [sample_future(h, rng, H) for _ in range(n)]
    raw = simulate(h, scene, futures, H, cfg.engine.dt_min)
    summ = {k: _summ(v) for k, v in raw.items()}
    for v in summ.values():
        v["days"] = H - h.m / 1440
    base_key = scene.actions[0].key
    base = summ[base_key]
    best_key = min(summ, key=lambda k: summ[k]["score"])
    gain = base["score"] - summ[best_key]["score"]
    min_gain = cfg.engine.daily_min_gain_yen if scene.kind in ("daily", "dog") else cfg.engine.min_gain_yen
    chosen = best_key if gain >= min_gain else base_key
    # 勝った未来の割合（同じ未来どうしで比べる）
    win = sum(1 for a, b in zip(raw[chosen], raw[base_key]) if a["score"] < b["score"] - 1) / n
    days = H - h.m / 1440
    ideal = ideal_per_day(cfg)
    options = []
    for a in scene.actions:
        s = summ[a.key]
        options.append({
            "key": a.key, "label": a.label, "default": a.default,
            **{k: round(s[k], 2) for k in METRICS}, "p10": round(s["p10"]), "p90": round(s["p90"]), "period": s["period"],
            "delta": {k: round(s[k] - base[k], 1) for k in ("elec_yen", "food_yen", "chore_min", "shopping_min",
                                                             "loss_g", "pref_yen", "score")},
            "gap_to_ideal": {
                "elec_yen": round(s["elec_yen"] - ideal["elec_yen"] * days),
                "food_yen": round(s["food_yen"] - ideal["food_yen"] * days),
                "chore_min": round(s["chore_min"] - ideal["chore_min"] * days),
                "loss_g": round(s["loss_g"] + cfg.food.plate_waste_g_day * days - ideal["loss_g"] * days),
            },
            "text": option_text(scene, a, s, base),
        })
    ch = next(o for o in options if o["key"] == chosen)
    return {
        "scene": scene.kind, "no": scene.no, "title": scene.title, "day": scene.day, "minute": scene.minute,
        "time": hm(scene.minute), "context": scene.context, "horizon_days": round(days, 2), "futures": n,
        "chosen": chosen, "changed": chosen != base_key, "gain_yen": round(gain), "win_rate": round(win, 2),
        "options": options,
        "message": family_message(scene, ch, next(o for o in options if o["key"] == base_key)),
        "compute_s": round(time.perf_counter() - t0, 2),
    }


# ---------------------------------------------------------------- 家族に見せる文
def _yen(x):
    return f"{'+' if x >= 0 else '−'}{abs(round(x)):,}円"


def _num(x, unit):
    return f"{'+' if x >= 0 else '−'}{abs(round(x))}{unit}"


def key_outcome(scene: Scene, s: dict) -> str:
    k = scene.kind
    if k in ("rain", "forecast_change"):
        return f"洗濯物が濡れる見込みは{round(s['today_wet'] * 100)}%"
    if k in ("fever", "late_mama"):
        q = s["today_quick"]
        return f"今夜の夕食は{'惣菜になりそう' if q >= 0.5 else '手作りできそう'}（惣菜になる見込み{round(q * 100)}%）"
    if k == "late":
        return f"食べ残して捨てる見込みは{round(s['loss_leftover_g'])}g"
    if k in ("food_spoil", "food_sale", "drink", "guests"):
        return f"この先{s.get('days', 6):.0f}日で捨てる食材は{round(s['loss_direct_g'])}gの見込み"
    if k in ("battery", "daily"):
        return f"夕方（17〜23時）に買う電気は{s['buy_evening_kwh']:.1f}kWhの見込み"
    if k == "cook":
        return f"この先{s.get('days', 6):.0f}日の食費は{round(s['food_yen']):,}円の見込み"
    if k == "dog":
        return f"この先{s.get('days', 2):.0f}日の電気代は{round(s['elec_yen']):,}円の見込み"
    if k == "wet":
        return f"この先{s.get('days', 3):.0f}日の家事は{round(s['chore_min'])}分の見込み"
    return ""


def option_text(scene, a, s, base):
    if a.default:
        return f"このままだと、{key_outcome(scene, s)}。"
    parts = []
    for k, label, f in (("elec_yen", "電気代", _yen), ("food_yen", "食費", _yen)):
        dv = s[k] - base[k]
        if abs(dv) >= 5:
            parts.append(f"{label}{f(dv)}")
    dc = (s["chore_min"] + s["shopping_min"]) - (base["chore_min"] + base["shopping_min"])
    if abs(dc) >= 3:
        parts.append(f"家事{_num(dc, '分')}")
    dl = s["loss_g"] - base["loss_g"]
    if abs(dl) >= 20:
        parts.append(f"食品ロス{_num(dl, 'g')}")
    tail = "、".join(parts) if parts else "お金と手間はほぼ同じ"
    return f"{a.label}と、{key_outcome(scene, s)}。{tail}（このままと比べて）。"


def family_message(scene, ch, base):
    """家族に送る短い文。"""
    if ch["key"] == base["key"]:
        return f"{scene.title}。いまの段取りのままで大丈夫そうです（{key_outcome(scene, base)}）。"
    return f"{scene.title}。{ch['text']}"


def render_md(rec: dict) -> str:
    """記事のスクショ用の表（Markdown）。"""
    L = [f"### {'あるある' + str(rec['no']) + '：' if rec['no'] else ''}{rec['title']}", "",
         f"- いつ: {rec['day'] + 1}日目 {rec['time']}（先の{rec['horizon_days']}日を{rec['futures']}通りの未来で比べた・計算{rec['compute_s']}秒）",
         f"- 見えていること: {_ctx_ja(rec)}",
         f"- **Home OS から家族へ:** {rec['message']}", "",
         "| 行動 | 電気代 | 食費 | 家事＋買い物 | 食品ロス | 決め手 | 点数（幅） | このままとの差 |",
         "|---|--:|--:|--:|--:|---|--:|--:|"]
    for o in rec["options"]:
        mark = "◎ " if o["key"] == rec["chosen"] else ""
        name = ("このままだと：" + o["label"].replace("このまま", "", 1).strip("（）")) if o["default"] else ("こうすると：" + o["label"])
        L.append(f"| {mark}{name} | {o['elec_yen']:,.0f}円 | {o['food_yen']:,.0f}円 | "
                 f"{o['chore_min'] + o['shopping_min']:.0f}分 | {o['loss_g']:.0f}g | {key_outcome_short(rec['scene'], o)} | "
                 f"{o['score']:,.0f}（{o['p10']:,}〜{o['p90']:,}） | {'' if o['default'] else format(-o['delta']['score'], '+,.0f') + '点'} |")
    L += ["", "点数＝電気代＋食費＋家事と買い物1分20円＋食品ロス1g1円＋好み（円に直したもの。小さいほど良い）。「このままとの差」は＋が得。", "",
          "理想との差（この期間・＋は理想より悪い。食費は買い物の日に大きく出る）:", "",
          "| 行動 | 電気代 | 食費 | 家事 | 食品ロス |", "|---|--:|--:|--:|--:|"]
    for o in rec["options"]:
        g = o["gap_to_ideal"]
        L.append(f"| {o['label']} | {g['elec_yen']:+,}円 | {g['food_yen']:+,}円 | {g['chore_min']:+}分 | {g['loss_g']:+}g |")
    L += ["", "各行動の一言:", ""] + [f"- {o['text']}" for o in rec["options"]]
    return "\n".join(L)


def key_outcome_short(kind, o):
    if kind == "rain":
        return f"濡れる {round(o['today_wet'] * 100)}%"
    if kind in ("fever", "late_mama"):
        return f"今夜が惣菜 {round(o['today_quick'] * 100)}%"
    if kind == "late":
        return f"食べ残し {o['loss_leftover_g']:.0f}g"
    if kind in ("food_spoil", "food_sale", "drink", "guests"):
        return f"捨てる {o['loss_direct_g']:.0f}g"
    if kind in ("battery", "daily"):
        return f"夕方の買電 {o['buy_evening_kwh']:.1f}kWh"
    if kind == "cook":
        return f"食費 {o['food_yen']:,.0f}円"
    if kind == "dog":
        return f"電気代 {o['elec_yen']:,.0f}円"
    if kind == "wet":
        return f"家事 {o['chore_min']:.0f}分"
    return ""


def _ctx_ja(rec):
    c, k = rec["context"], rec["scene"]
    if k in ("rain", "forecast_change"):
        return f"{hm(c['rain_from'])}ごろから雨の確率{round(c['rain_p'] * 100)}%の予報{'（雨雲が近い）' if c['nowcast'] else ''}。洗濯物は{'外' if c['laundry'] == 'out' else '洗濯中'}"
    if k == "fever":
        return f"子{c['child']}が発熱、{'ママ' if c['carer'] == 'wife' else 'パパ'}が看る。今日は{'買い物の日' if c['shop_day'] else '買い物なし'}{'（2日目）' if c['second_day'] else ''}"
    if k == "late_mama":
        return "ママから「今日は遅くなる（19時より後）」の連絡"
    if k == "late":
        return "パパから「遅くなる、夕飯はいらない」の連絡"
    if k == "food_spoil":
        return f"{CAT_JA[c['cat']]} {c['g']}gが傷みかけ（表示の期限まであと{c['label_left']}日）"
    if k == "food_sale":
        return f"{CAT_JA[c['cat']]} {c['g']}gを{round(c['discount'] * 100)}%引きで買った"
    if k == "daily":
        return f"朝の蓄電池の残り{c['soc']}kWh、今日と明日の予報"
    if k == "drink":
        return f"「今日は飲み会（残業）で夕食はいらない」。冷蔵庫に肉・魚{c['meat_g']}g・野菜{c['veg_g']}g"
    if k == "guests":
        return f"子や孫が{c['n']}人、今夜の夕食に来る連絡。冷蔵庫に肉・魚{c['meat_g']}g・野菜{c['veg_g']}g"
    if k == "cook":
        return (f"「今から帰る」。家に着くのは {hm(c['eta'])} ごろ。冷蔵庫に肉・魚{c['meat_g']}g・野菜{c['veg_g']}g・"
                f"卵や豆腐など{c['other_g']}g。今週の自炊は{c['week']}回")
    if k == "dog":
        return f"今日の気温の予報は{c['temp_min']:.0f}〜{c['temp_max']:.0f}℃。日中は犬だけが留守番"
    if k == "wet":
        return f"洗濯物が雨に{c['rain_min']}分当たって濡れている"
    if k == "battery":
        return f"明日の発電は晴れの日の{round(c['solar_ratio_tomorrow'] * 100)}%の予報、蓄電池の残り{c['soc']}kWh"
    return ""

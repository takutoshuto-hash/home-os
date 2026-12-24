"""夕方から寝るまでの時間の使い方: だれが・何時から何時まで・何の家事をしたか（House.track=True のとき、1日の終わりに作る）。

家の中の家事の合計（統計に合わせた1日240分）は変えない。合計のうち夕方以降にする分を、時刻と人に割り振るだけ。
そこから「17〜21時に、親のどちらかが家にいて家事をしておらず、子どもも家にいる分数」（kid_min）を出す。

割り振りの決まり（根拠のないものはすべて [推測]。感度は ideal_trial.py で見る）
- 統計で分かるのは1日の合計だけ: 平日の家事は 夫24分・妻206分（社会生活基本調査2021 第16-1表、共働き・夫婦と子供）。
  時間帯別の値は手元にないので、時刻への割り振りは [推測]。
- 夕食: 家の中で夕食作りが始まった時刻から、作る → 食べる30分（家事に数えない）→ 片付け。
  手作り 作る45＋片付け30、簡単な料理 20＋20、惣菜 並べる5＋片付け15（合計は chores の値と同じ）。
- 洗濯物をたたむ15分: 平日は夕食の片付けのあと。
- 掃除と雑事の118分: 平日は 朝28・夕食のあと60・21時より後30。休みの日は 昼88・21時より後30。
- する人: ママが家にいればママ、いなければパパ。夕食の片付けだけは、パパが家にいればパパ。21時までは、2人が同時に家事をすることはない。
- 21時までに終わらない分は、そのまま21時より後に続ける。
- 後に回す（House.defer）: night＝21時より後に、tomorrow＝次の日の夕方の分に足す（次の日の時間がその分減る）。
"""
from __future__ import annotations

FROM, TO = 1020, 1260            # 17:00〜21:00。小学4〜6年の平日の就寝は平均21:46（博報堂教育財団 2025-03 発表）。低学年はもっと早いので21時 [推測]
EAT = 30
TIDY = {"before": 60, "after": 30}       # 掃除と雑事118分のうち、平日の夕食のあと／21時より後にする分 [推測]
PREP = {"quick": 5, "simple": 20}        # 作る時間。ほかは45分。残りが片付け
JA = {"cook": "夕食を作る", "cleanup": "夕食の片付け", "fold": "洗濯物をたたむ", "tidy": "掃除・雑事", "wet": "洗濯のやり直し",
      "freeze": "下ごしらえ・冷凍", "carry": "前の日から回した家事", "tidy_night": "掃除・雑事"}


def timeline(h) -> dict:
    """1日の終わり（_end_day）に呼ぶ。"""
    wd, df = h.wd, h.defer
    dinner = next(((m, g) for w, m, g in h.clog if w == "dinner"), None)
    late = [(w, g) for w, m, g in h.clog if (w == "fold" and wd.workday) or (w in ("fold", "wet", "freeze") and m >= FROM)]
    before = [("carry", h.carry)] if h.carry else []
    night, carry_next = [], 0.0
    jobs = []                                     # 夕食のあとの家事
    start, cook = FROM, 0
    k = h.cfg.get("chore_x", 1)                   # 家事の時間の倍率（本当の家をずらす確かめ shift.py だけ。ふだんは1）
    blocks = []                                   # (始まり, 終わり, だれ, 何)
    if dinner:
        start, total = dinner[0] // 5 * 5, dinner[1]
        cook = min(total, PREP.get(h.met["dinner"], 45) * k)
        jobs.append(("cleanup", total - cook))
    tidy_eve = TIDY["before"] * k if wd.workday else 0
    jobs += before + late + ([("tidy", tidy_eve)] if tidy_eve else [])
    todo = []
    for w, g in jobs:
        to = df.get("cleanup" if w == "cleanup" else "fold" if w == "fold" else "tidy" if w in ("tidy", "carry") else "")
        if to == "tomorrow":
            carry_next += g
        elif to == "night":
            night.append((w, g))
        else:
            todo.append((w, g))
    night.append(("tidy_night", TIDY["after"] * k))

    def who(w, t):
        w_home, h_home = h.home("wife", min(t, 1439)), h.home("husband", min(t, 1439))
        if w == "cleanup" and h_home:
            return "husband"
        return "wife" if w_home else "husband" if h_home else None

    def put(w, g, t):
        while g > 0.01 and t < 1800:
            p = who(w, t)
            if p is None:                         # だれもいない間は待つ
                t += 5
                continue
            e = t
            while g > 0.01 and who(w, e) == p:
                d = min(5, g)
                e, g = e + d, g - d
            blocks.append((t, e, p, w))
            t = e
        return t

    t = start
    if dinner:
        t = put("cook", cook, t) + EAT
    for i, (w, g) in enumerate(todo):
        t = put(w, g, t)
    t = max(t, TO)
    for w, g in night:
        t = put(w, g, t)
    kid, both = 0, {"husband": 0, "wife": 0}
    for x in range(FROM, TO, 5):
        if not h.home("kids", x):
            continue
        free = [p for p in ("wife", "husband") if h.home(p, x) and not any(a < x + 5 and b > x for a, b, q, _ in blocks if q == p)]
        kid += 5 if free else 0
        for p in free:
            both[p] += 5
    mins = {p: sum(b - a for a, b, q, _ in blocks if q == p) for p in ("wife", "husband")}
    return {"kid_min": kid, "kid_wife": both["wife"], "kid_husband": both["husband"], "end": max((b for _, b, _, _ in blocks), default=TO),
            "after21": sum(b - max(a, TO) for a, b, _, _ in blocks if b > TO), "after22": sum(b - max(a, 1320) for a, b, _, _ in blocks if b > 1320),
            "dinner_at": dinner[0] if dinner else None, "dinner": h.met["dinner"], "carry_next": carry_next,
            "eve_wife": mins["wife"], "eve_husband": mins["husband"], "workday": wd.workday, "weekday": wd.weekday, "blocks": blocks}

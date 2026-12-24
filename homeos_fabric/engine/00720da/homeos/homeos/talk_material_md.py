"""talk_material の数を、読みやすい md 1枚にする（良い悪いは書かない）。"""
from __future__ import annotations

import csv
import json
from collections import Counter, defaultdict
from datetime import date

from .propose import NAME
from .talk_material import DIR, GROUP, MEAS, MJ, OF, SUB, ja
from .world import hm

DEC = {"kid_short": 1, "no_handmade": 2, "yen": 0, "after21": 1, "paid": 0, "time": 0, "broken": 2}
WEEK = "月火水木金土"


def rd(p):
    with open(p, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def n(v, m, sign=True):
    if v in (None, ""):
        return "—"
    v = float(v)
    s = f"{v:{'+' if sign else ''},.{DEC[m]}f}"
    return "0" if float(s.replace(",", "")) == 0 else s.replace("-", "−")


def t(m):
    return "—" if m is None else hm(int(m)) if m < 1440 else f"翌{hm(int(m) - 1440)}"


def part1():
    R = rd(DIR / "scenes_by_policy.csv")
    X = json.loads((DIR / "examples.json").read_text(encoding="utf-8"))
    L = ["## 1. 場面ごと × 方針4つ", "",
         "台帳（よくある家族、開発用の種11〜15、2つの暦で10年）の場面を、そのまま使った。方針が選んだ行動は、守る条件・譲れるお金（週1,000円）・幅を今までと同じにして、その場で計算したもの。",
         "差は、その場面で行動を変えたときの、本当の天気と帰宅で暮らした**週の終わりまで**の差（今のままとの差。マイナスが減る向き）。「行動を変えた場面」だけで数えた。", ""]
    for g, evs in GROUP.items():
        A = {(r["event"], r["policy"]): r for r in R if r["group"] == g}
        k0 = A["全部", "family_time"]
        L += [f"### {g}（{k0['scenes']}場面）", "", "**(a) 「今のまま」になる場面の割合**", "",
              "| 場面 | " + " | ".join(NAME.values()) + " |", "|---|" + "--:|" * 4]
        for e in ("全部", *evs) if len(evs) > 1 else ("全部",):
            L.append(f"| {SUB.get(e, '全部')}（{A[e, 'family_time']['scenes']}） | " + " | ".join(f"{float(A[e, p]['keep_share']):.0%}" for p in NAME) + " |")
        L += ["", "**(b) 行動を変えた場面での差**（まん中［下から1割〜上から1割］。下の段は、その数が悪くなった（増えた）場面の数）", "",
              "| 方針（変えた場面） | " + " | ".join(MJ[m] for m in MEAS) + " | 目標以外の3つのどれかが悪くなった |", "|---|" + "--:|" * 6]
        for p in NAME:
            r = A["全部", p]
            c = int(r["changed"])
            if not c:
                L.append(f"| {NAME[p]}（0） | " + " | ".join("—" for _ in MEAS) + " | — |")
                continue
            L.append(f"| {NAME[p]}（{c}） | " + " | ".join(f"{'**' if m == OF[p] else ''}{n(r[m + '_med'], m)}{'**' if m == OF[p] else ''}［{n(r[m + '_p10'], m)}〜{n(r[m + '_p90'], m)}］<br>悪くなった {r[m + '_worse']}" for m in MEAS) + f" | {r['other_worse']} |")
        L += ["", "太字はその方針の目標。", "", "**(c) よく選ばれた行動の上位3つ**（行動を変えた場面の中で。（ ）は場面の数）", "", "| 方針 | 1 | 2 | 3 |", "|---|---|---|---|"]
        for p in NAME:
            r = A["全部", p]
            L.append(f"| {NAME[p]} | " + " | ".join(r.get(f"top{i}") or "—" for i in (1, 2, 3)) + " |")
        L += ["", "**(d) 実際の場面を1つずつ**（選び方は作る前に決めた: 行動を変えた場面を、その方針の目標の実際の差で並べた、まん中）", ""]
        for x in (x for x in X if x["group"] == g):
            f, a = x["five"], x["actual"]
            L += [f"#### {NAME[x['policy']]}: 暦{x['calendar']}・種{x['seed']}・{x['date']} {x['time']}" + ("" if x["from_changed"] else "（行動を変えた場面がないので、全部の場面から）"), "",
                  f"1. **何が変わった**: {f['what']}", f"2. **どうする**: {f['do']}", f"3. **なぜ**: {f['why']}",
                  f"4. **お金・時間・予定（見込み）**: お金 {f['effect']['yen']:+,}円、家事と買い物 {f['effect']['time_min']:+,}分。{f['effect']['plan']}", f"5. **暮らしへの効き目（見込み）**: {f['life']}", "",
                  "実際（本当の天気と帰宅で、週の終わりまで。今のままとの差）: " + "、".join(f"{MJ[m]} {n(a[m], m)}" for m in MEAS) + "。", ""]
    return L


def part2():
    W = json.loads((DIR / "week.json").read_text(encoding="utf-8"))
    Y = rd(DIR / "years.csv")
    H = {h["policy"]: h for h in W["homes"]}
    names = {"usual": "今までどおり", **NAME}
    ev = {"rain_tomorrow": "明日の予報が雨に", "rain_today": "今日の予報が雨に", "gone_tomorrow": "明日の雨が消えた", "gone_today": "今日の雨が消えた", "rain": "予報にない雨", "fever": "発熱", "late": "パパが遅くなる", "late_mama": "ママが遅くなる"}
    L = ["## 2. 同じ家・同じ1週間で、方針だけを変えて", "",
         f"週: 暦{W['calendar']}・種{W['seed']}、{W['monday']}（月）からの6日。選び方は作る前に決めた（月〜金に「雨の予報に変わった・発熱・遅くなる連絡」の3つがそろう最初の週。{W['weeks_seen']}週のうち{W['position']}番目、3つそろう週は{W['weeks_with_3']}）。",
         "家は、その週の前までは「今までどおり」で暮らし（4つとも同じ家）、その週の場面だけ、方針の勧めを入れた。" + ("週より前の数は、5つの家で同じだった。" if all(W["before_same"]) else "**週より前の数が同じでない家がある。**"), "",
         "### 日ごとの勧め", "", "| 日 | 時刻・場面 | " + " | ".join(NAME.values()) + " |", "|---|---|" + "---|" * 4]
    rows = defaultdict(dict)
    for p in NAME:
        for x in H[p]["log"]:
            rows[x["target"], x["date"], x["time"], x["event"]][p] = x["do"]
    for (tg, d, tm, e), v in sorted(rows.items()):
        L.append(f"| {tg[5:]}（{(WEEK + '日')[date.fromisoformat(tg).weekday()]}） | {d[5:]} {tm} {ev[e]} | " + " | ".join(v.get(p, "—") for p in NAME) + " |")
    L += ["", "### 日ごとの暮らし（夕食・作り始め・家事の終わり・子どもとの時間）", "", "| 日 | " + " | ".join(names.values()) + " |", "|---|" + "---|" * 5]
    DJ = {"handmade": "手作り", "stock": "あるもので", "simple": "簡単", "quick": "惣菜", "out": "外食", "bento": "弁当"}
    for i in range(6):
        L.append(f"| {WEEK[i]} | " + " | ".join(f"{DJ.get(h['days'][i]['dinner'], h['days'][i]['dinner'])} {t(h['days'][i]['dinner_at'])}・{t(h['days'][i]['end'])}・{h['days'][i]['kid_min']}分" for h in (H[k] for k in names)) + " |")
    L += ["", "### 週の終わり（月〜土）と、10年の平均", "",
          "「この週」は、今までどおりは値、方針は今までどおりとの差。「10年」は、勧めを1年ずっと入れ続けた家の、1週間あたりの今までどおりとの差（10年の平均）。",
          "置き方が違う（この週はその週だけ入れた家、10年は入れ続けた家）ので、この週の差と10年の差は、同じ物差しではない。", "",
          "| 数 | 今までどおり（この週） | " + " | ".join(f"{v}（この週／10年）" for v in NAME.values()) + " |", "|---|--:|" + "--:|" * 4]
    for m in (*MEAS, "time", "broken"):
        ja_ = MJ.get(m) or {"time": "家事と買い物の時間（分）", "broken": "守る条件の破り（回）"}[m]
        u = H["usual"]["week"][m]
        cells = []
        for p in NAME:
            y = [r for r in Y if r["policy"] == p]
            avg = sum(float(r["d_" + m]) for r in y) / sum(int(r["weeks"]) for r in y)
            cells.append(f"{n(H[p]['week'][m] - u, m)}／{n(avg, m)}")
        L.append(f"| {ja_} | {n(u, m, False)} | " + " | ".join(cells) + " |")
    return [*L, ""]


def part3():
    from .talk_material import ALL, PAIRS
    K = {r["event"]: r for r in rd(DIR / "split_kinds.csv")}
    PR = {r["event"]: r for r in rd(DIR / "split_pairs.csv")}
    E = {(r["event"], r["policy"]): r for r in rd(DIR / "split_effects.csv")}
    Wk = rd(DIR / "split_weeks.csv")
    M = json.loads((DIR / "split_meeting.json").read_text(encoding="utf-8"))
    pc = lambda v: f"{float(v):.0%}"      # noqa: E731
    evs = (*ALL, "全部")
    L = ["## 3. 方針で勧めが分かれる割合", "",
         "台帳（よくある家族、開発用の種で10年、5,530場面）の場面ごとに、4つの方針がその場で選んだ行動の組み合わせを比べた。どの場面も「今までどおりの家」から見たもので、前の場面の勧めは入っていない。暮らしは計算し直していない。", "",
         "### (1) 4つの方針の勧めが何通りになったか（場面の割合）", "",
         "| 場面（数） | 4つとも「今のまま」 | 4つとも同じ行動 | 2通り | 3通り | 4通り |", "|---|--:|--:|--:|--:|--:|"]
    for e in evs:
        r = K[e]
        L.append(f"| {ALL.get(e, '全部')}（{r['scenes']}） | {pc(r['all_keep'])} | {pc(r['same_act'])} | {pc(r['n2'])} | {pc(r['n3'])} | {pc(r['n4'])} |")
    L += ["", "### (2) 方針の組ごとに、勧めが違った場面の割合", "", "| 場面 | " + " | ".join(f"{NAME[a]}／{NAME[b]}" for a, b in PAIRS) + " |", "|---|" + "--:|" * 6]
    for e in evs:
        L.append(f"| {ALL.get(e, '全部')} | " + " | ".join(pc(PR[e][f'{a}|{b}']) for a, b in PAIRS) + " |")
    L += ["", "### (3) 勧めが分かれた場面で、それぞれの方針の勧めを入れたときの差", "",
          "本当の天気と帰宅で、週の終わりまでの差（今のままとの差）。まん中［下から1割〜上から1割］。", "",
          f"全部の場面（分かれた {E['全部', 'family_time']['split']}場面）:", "", "| 方針 | " + " | ".join(MJ[m] for m in MEAS) + " |", "|---|" + "--:|" * 5]
    for p in NAME:
        r = E["全部", p]
        L.append(f"| {NAME[p]} | " + " | ".join(f"{'**' if m == OF[p] else ''}{n(r[m + '_med'], m)}{'**' if m == OF[p] else ''}［{n(r[m + '_p10'], m)}〜{n(r[m + '_p90'], m)}］" for m in MEAS) + " |")
    L += ["", "場面の種類ごとの、まん中だけ（方針の順: 家族の時間／食を楽しむ／お金をためる／ゆとり）:", "", "| 場面（分かれた数） | " + " | ".join(MJ[m] for m in MEAS) + " |", "|---|" + "---|" * 5]
    for e in ALL:
        L.append(f"| {ALL[e]}（{E[e, 'family_time']['split']}） | " + " | ".join("／".join(n(E[e, p][m + '_med'], m) for p in NAME) for m in MEAS) + " |")
    ex = next(w for w in Wk if (w["calendar"], w["seed"], w["monday"]) == ("2025", "12", "2025-09-08"))
    L += ["", "### (4) 週ごとの、勧めが分かれた場面の数（490週。月〜土の段取りを決める場面）", "",
          "「出来事だけ」は、普通の平日（朝5時・前の夜21時）を除いた場面。2章の例の週の家は、出来事の場面にだけ勧めを入れている。", "",
          "| 数える場面 | 0 | 1 | 2 | 3以上 | 例の週（2025-09-08・種12） |", "|---|--:|--:|--:|--:|---|"]
    for k, ja_ in (("split_events", "出来事だけ"), ("split", "普通の平日も入れて")):
        c = Counter(min(int(w[k]), 3) for w in Wk)
        x = int(ex[k])
        L.append(f"| {ja_} | " + " | ".join(pc(c[i] / len(Wk)) for i in range(4)) + f" | {x}（これより多い週 {sum(int(w[k]) > x for w in Wk)}、同じ週 {sum(int(w[k]) == x for w in Wk) - 1}） |")
    v = sorted(int(w["split"]) for w in Wk)
    L += ["", f"普通の平日も入れると、1週間に分かれる場面の数は {v[0]}〜{v[-1]}（まん中 {v[len(v) // 2]}）。",
          "2章の例の週では、勧めが分かれたのは出来事の7場面のうち1つ（金曜朝の「今日の予報が雨に」）だった。台帳では、この週の出来事で分かれたのは2つ（金曜朝の予報と、同じ朝7時の発熱）。2章の家は、朝5時に入れた勧めで夕食がもう決まっていたので、7時の発熱では4つとも「今のまま」になった。台帳の場面は、どれも今までどおりの家から見たもの。この週で分かれたほかの4場面は、普通の平日。", "",
          "### (5) 本番の4つの家で、会議で決めた習慣と約束（読むだけ。回し直していない）", "",
          "習慣: " + "／".join(f"{NAME[p]} → {h}" for p, h in M["habits"].items()) + "。", "",
          "| 場面 | " + " | ".join(NAME.values()) + " | 中身の数 |", "|---|---|---|---|---|--:|"]
    EJ = {"rain_tomorrow": "明日の予報が雨に", "gone_tomorrow": "明日の雨が消えた", "rain_today": "今日の予報が雨に", "gone_today": "今日の雨が消えた", "rain": "予報にない雨", "fever": "発熱", "late": "パパの連絡", "late_mama": "ママの連絡"}
    dif = 0
    for e, x in M["promises"].items():
        keys = [x[p]["key"] for p in NAME]
        top = Counter(keys).most_common(1)[0][1]
        dif += len(keys) - top
        L.append(f"| {EJ[e]} | " + " | ".join(ja(k) for k in keys) + f" | {len(set(keys))} |")
    same = sum(len({x[p]["key"] for p in NAME}) == 1 for x in M["promises"].values())
    L += ["", f"8種類のうち、4つの方針で約束が同じだったのは {same}種類。32の約束のうち、その種類でいちばん多い中身と違うものは {dif}。約束は、開発用の種11〜14の家が出会った場面から、種類ごとに1つ選んだもの（four_homes の決まり）。", ""]
    return L


def main():
    L = ["# 話し合いの材料: 場面ごとの勧めと、同じ週を方針だけ変えたとき", "",
         "仮想の家のシミュレーション（よくある家族。共働き・子ども2人）。開発用の種11〜15だけで、本番の種（901〜905）は使っていない。結論や良い悪いは書いていない。",
         "方針は家族会議で決める4つ（家族の時間・食を楽しむ・お金をためる・ゆとり）。どれも、守る条件（夕食は20:30まで、22時を過ぎる日は週1日まで、家事は23:30でやめる、食費は週25,000円まで、簡単な料理と惣菜は週2日まで）を先に見る。",
         "作り方は `homeos/計画_設定と評価_2026-12-16.md` の8章「本人と発表の形を話し合う材料」に、作る前に書いた。道具は `homeos/talk_material.py`。", "",
         *part1(), *part2(), *part3(), "## 読むときの注意", "",
         "- 差は、場面ごとに「その場面で1回だけ行動を変えた」ときの週の終わりまでの差。1年続けたときの差ではない（1年続けた家は wide.md の L・N）。",
         "- 見込み（5項目の4・5）は、選ぶのに使ったのとは別の10通りの未来の平均。実際は1回だけの暮らし。",
         "- 例の場面は1つずつで、その方針の典型とは言えない。選び方を先に決めて、そのまま出した。",
         "- 方針の目標の幅（15分・0.5日・100円・15分）より小さい差は、方針の決まりでは「ほぼ同じ」とみなす。",
         "- 2章の家は、出来事の場面（予報の変化・予報にない雨・発熱・遅くなる連絡）にだけ勧めを入れ、普通の平日の朝と前の夜には入れていない（four_homes の Home OS と同じ）。10年の平均も同じ。1章と3章の台帳には、普通の平日も入っている。",
         "- 「払ったお金」は食費と電気代。「お金」はそこから、残った食材の値段を引いたもの。", ""]
    (DIR / "話し合いの材料.md").write_text("\n".join(L), encoding="utf-8")
    print(len(L), "行")

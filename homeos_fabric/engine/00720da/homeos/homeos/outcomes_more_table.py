"""outcomes_more.py の表（out/outcomes/more.md）。"""
from collections import defaultdict

from .outcomes import GOAL, WD
from .outcomes_more import CALLS, DIR, EIGHT, rd
from .outcomes_table import EVJ, JA, LIM, PJ, UNIT, f, ja, pc

QE = {"quiet_morning": "普通の平日の朝（5時）", "quiet_evening": "普通の平日の前の夜（21時）"}
CJ = {"target_weekday": "曜日", "weekday": "曜日", "see_dinner_plan": "元の夕食", "see_fridge_dinners": "冷蔵庫で作れる夕食", "see_week_shops": "その週のそれまでの買い物の回数", "see_yday_dinner": "前の日の夕食",
      "see_usual_mama": "ママのいつもの帰宅（前20日のまん中）", "see_usual_papa": "パパのいつもの帰宅（前20日のまん中）", "real_mama_return": "ママのその日の帰宅【あとで分かる】", "real_papa_return": "パパのその日の帰宅【あとで分かる】",
      "time": "連絡の時刻", "see_shop_plan": "今日の買い物の予定", "real_papa_delay": "パパの遅れ【あとで分かる】", "real_mama_delay": "ママの遅れ【あとで分かる】"}
G4 = list(GOAL)


def num(r):
    o = {}
    for k, v in r.items():
        try:
            o[k] = float(v) if k not in ("value", "limit") else v
        except ValueError:
            o[k] = v
    return o


def keep_md(L):
    R = [num(r) for r in rd("m1_keep.csv")]
    G = defaultdict(list)
    for r in R:
        G[r["kind"], r["event"], r["goal"], r["limit"], r["action"]].append(r)
    S = lambda v, c: sum(r[c] for r in v)                # noqa: E731
    L += ["## 1. 同じ行動を続けた家", "", "今までどおりの家との差。「実際」は毎回続けた1年、「足し合わせ」は台帳の1回だけの差を足したもの。10年の合計を、週の数（490週）で割った**1週間あたり**。お金は、残った食材の分を引いた。「破った数」は守る条件を破った数で、（ ）は今までどおりの家の数。", "",
          "行動は、同じ10年の台帳で選んだもの（良く見えるほうへ寄る）。「どれで選んだか」は、台帳のまとめの3のどの行に出た行動か。", ""]
    fx = defaultdict(list)
    for r in rd("t3_fixed.csv"):
        fx[r["event"], r["fixed"]].append(f"{PJ[r['goal']]}{'' if r['limit'] == '1' else '（制限なし）'}")
    head = ["| {} | 入れた回数（年） | 子どもとの時間の不足（分） 実際／足し合わせ | 手作りでない日 実際／足し合わせ | お金（円） 実際／足し合わせ | 21時より後の家事（分） 実際／足し合わせ | 破った数 実際／足し合わせ（今まで） | 破った中身（実際） | 家事と買い物（分） |", "|---|--:|--:|--:|--:|--:|--:|---|--:|"]

    def line(name, v):
        w = S(v, "weeks")
        pr = lambda c: f"{f(S(v, 'real_' + c) / w, c)}／{f(S(v, 'sum_' + c) / w, c)}"                       # noqa: E731
        vv = {"v_dinner": "夕食20:30", "v_late": "22時すぎ", "v_stop": "23:30", "v_food": "食費", "v_easy": "簡単な料理の日数"}
        why = "、".join(f"{t} {S(v, 'real_' + c) / w:+.2f}" for c, t in vv.items() if abs(S(v, "real_" + c) / w) >= 0.05) or "—"
        return f"| {name} | {S(v, 'applied') / len(v):.0f} | " + " | ".join(pr(c) for c in G4) + f" | {S(v, 'real_broken') / w:+.2f}／{S(v, 'sum_broken') / w:+.2f}（{S(v, 'usual_broken') / w:.2f}） | {why} | {f(S(v, 'real_time') / w, 'time')} |"
    for ev in EVJ:
        V = {k: v for k, v in G.items() if k[0] == "one" and k[1] == ev}
        if V:
            L += [f"### {EVJ[ev]}", "", head[0].format("続けた行動（どれで選んだか）"), head[1]] + [line(f"{ja(k[4])}（{'・'.join(fx[ev, k[4]])}）", v) for k, v in V.items()] + [""]
    L += ["### 8種類の場面を全部、続けた家", "", "場面の種類ごとに、その目標で「いつも同じ行動」に出たものを、全部まとめて続けた。", "", head[0].format("目標"), head[1]]
    L += [line(f"{PJ[k[2]]}（{LIM[int(k[3])]}）", v) for k, v in G.items() if k[0] == "eight"]
    L += ["", "**1回だけの足し合わせとのずれ**（どの組も1場面ごとでなく、1週間あたり）", "", "| 続けた行動の数 | 子ども（分）: ずれの大きさのまん中 | 手作り（日） | お金（円） | 21時より後（分） | 破った数 |", "|---|--:|--:|--:|--:|--:|"]
    for nm, ks in (("場面1種類ごと（普通の平日を除く）", [k for k in G if k[0] == "one" and k[1] in EIGHT]), ("普通の平日の朝・前の夜", [k for k in G if k[0] == "one" and k[1].startswith("quiet")]), ("8種類まとめて", [k for k in G if k[0] == "eight"])):
        e = {c: sorted(abs(S(G[k], "real_" + c) - S(G[k], "sum_" + c)) / S(G[k], "weeks") for k in ks) for c in (*G4, "broken")}
        L.append(f"| {nm}（{len(ks)}通り） | " + " | ".join(f"{e[c][len(e[c]) // 2]:.2f}（最大 {e[c][-1]:.2f}）" for c in (*G4, "broken")) + " |")
    L += ["", "- お金のずれは、普通の平日に買い物のしかたを変える行動（ネットスーパー・パパが買って帰る）を続けたときだけ大きい（1週間に160〜370円、足し合わせより得が小さい）。買い物を変えない行動では約8円。理由は確かめていない。",
          "- 子どもとの時間で1つだけ大きくずれた「前の夜・部屋干し＋パパが買って帰る＋遅くても手作り」は、続けると冷蔵庫が先に空になり、夕食がパパの買い物を待って遅くなる日が増えるため（1年分の日ごとで確かめた。例: 2026-01-21 の夕食の作り始めが18:25→19:30）。待つ間は子どもと過ごす時間に数えられ、家事は21時より後へずれる。", ""]


def days_md(L):
    GR, CR, PA, BE, LA = [rd(f"m2_{k}.csv") for k in ("group", "cross", "parts", "best", "ladder")]
    L += ["## 2. 普通の平日の中身", ""]
    L += ["### 習慣か、その日の提案か", "", "選び方を細かくしていったときの、1場面あたりの平均の差。マイナスが良い。㋐〜㋓は別の4年で選び、残した年で測った。㋔はエンジンの見込みで場面ごとに選んだもの（「今のまま」の線とお金の上限は使わない）。㋕はあとから選んだ上限。（ ）は守る条件を破った数の差。", "",
          "| 場面 | 目標 | 選び方 | ㋐いつも同じ | ㋑曜日ごと | ㋒曜日＋見えること1つ | ㋓曜日＋あとで分かること1つ | ㋔場面ごとに見込みで | ㋕あとから一番 |", "|---|---|---|--:|--:|--:|--:|--:|--:|"]
    for r in map(num, LA):
        L.append(f"| {QE[r['event']]} | {PJ[r['goal']]}（{UNIT[r['goal']]}） | {LIM[int(r['limit'])]} | " + " | ".join(f"{f(r[k], r['goal'])}（{r['broken_' + k]:+.2f}）" for k in ("same", "weekday", "see", "real", "engine", "best")) + " |")
    L += ["", "㋐の「いつも同じ1つ」も、曜日によらない習慣として決められる。㋐と㋑が同じくらいなら、曜日で変える必要は小さい。", "", "㋒・㋓で、曜日ごとの中で使った分け方（かっこは、選ばれた回数。10年×5曜日＝50）。分けても平均が変わらない曜日では、列の並びで先にある `month` などが選ばれるので、食を楽しむの `month` に意味はない:", ""]
    for r in map(num, LA):
        if int(r["limit"]):
            L.append(f"- {QE[r['event']]}・{PJ[r['goal']]}: ㋒ {r['columns_see'][:150]}／㋓ {r['columns_real'][:150]}")
    for ev in QE:
        L += ["", f"### {QE[ev]}: 曜日ごと", "", "「ある割合」は、守る条件を増やさずに幅を超えて良くなる行動がある場面の割合。", "", "| 曜日 | 場面の数 | " + " | ".join(f"{PJ[g]} ある割合／一番の差の平均" for g in G4) + " |", "|---|--:|" + "--:|" * 4]
        gr = {(r["goal"], r["column"], r["value"]): r for r in map(num, GR) if r["event"] == ev and r["limit"] == "1"}
        for d in WD[:5]:
            r0 = gr[G4[0], "target_weekday", d]
            L.append(f"| {d} | {r0['scenes']:.0f} | " + " | ".join(f"{pc(gr[g, 'target_weekday', d]['any_better'])}／{f(gr[g, 'target_weekday', d]['best_mean'], g)}" for g in G4) + " |")
        L += ["", "#### 1つだけ変えて良くなる場面の割合（曜日ごと・守る条件を増やさない）", "", "| 目標 | 行動 | 月 | 火 | 水 | 木 | 金 |", "|---|---|" + "--:|" * 5]
        pa = {(r["goal"], r["part"], r["weekday"]): r for r in map(num, PA) if r["event"] == ev}
        for g in G4:
            ps = [p for p in JA if max((pa[g, p, d]["better_keep"] for d in WD[:5] if (g, p, d) in pa), default=0) >= 0.1]
            for p in ps:
                L.append(f"| {PJ[g]} | {JA[p]} | " + " | ".join(pc(pa[g, p, d]["better_keep"]) if (g, p, d) in pa else "選べない" for d in WD[:5]) + " |")
        L += ["", "#### 様子で分けると", "", "| 分け方 | 値 | 場面の数 | " + " | ".join(f"{PJ[g]} ある割合／一番の差の平均／この区切りでの1つの行動" for g in G4) + " |", "|---|---|--:|" + "---|" * 4]
        for c in ("see_dinner_plan", "see_fridge_dinners", "see_week_shops", "see_yday_dinner", "see_usual_mama", "see_usual_papa", "real_mama_return", "real_papa_return"):
            for v in sorted({k[2] for k in gr if k[1] == c}, key=lambda s: (len(s.split(":")[0]) if ":" in s else 0, s)):
                r = gr[G4[0], c, v]
                if r["scenes"] >= 20:
                    L.append(f"| {CJ[c]} | {v} | {r['scenes']:.0f} | " + " | ".join(f"{pc(gr[g, c, v]['any_better'])}／{f(gr[g, c, v]['best_mean'], g)}／{ja(gr[g, c, v]['here'])}" for g in G4) + " |")


def calls_md(L):
    GR, KN = rd("m3_group.csv"), rd("m3_know.csv")
    L += ["", "## 3. 帰宅の連絡の中身", "", "### 知っていることの差", "", "未来30通りの見込みで、場面ごとにいちばん良い行動を選び、その実際を測った（マイナスが良い）。「良くなった年」は、「見えることだけ」より良い年の数（10年中）。「行動が変わった」は、「見えることだけ」と違う行動になった場面の割合。", "",
          "| 連絡 | 目標 | 選び方 | 場面の数 | いつも同じ行動（別の年） | 見えることだけ | ＋もう一人の帰宅 | ＋本人の帰宅 | ＋両方 | あとから一番 | もう一人: 変わった・良くなった年 | 両方: 変わった・良くなった年 |", "|---|---|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|"]
    fx = {(r["event"], r["goal"], r["limit"]): float(r["fixed_heldout"]) for r in rd("t3_fixed.csv") if r["fixed_heldout"]}
    for r in map(num, KN):
        g = r["goal"]
        L.append(f"| {EVJ[r['event']]} | {PJ[g]}（{UNIT[g]}） | {LIM[int(r['limit'])]} | {r['scenes']:.0f} | {f(fx[r['event'], g, r['limit']], g)} | " + " | ".join(f"{f(r[k], g)}（{r[k + '_broken']:+.2f}）" for k in ("see", "other", "own", "both")) + f" | {f(r['best'], g)} | " + " | ".join(f"{pc(r[k + '_changed'])}・{r[k + '_years']:.0f}年" for k in ("other", "both")) + " |")
    L += ["", "（ ）は守る条件を破った数の差。", "",
          "**「守る条件を増やさない」の行は、知っていることの値打ちの比べ方としては素直でない**（結果を見たあとに、4年分の中身で確かめて分かった）。守る条件は「破る見込みの増え方が0.1まで」で見ている。相手の帰宅を知らないと、破る見込みがいろいろな未来で薄まって0.1に収まり、知ると「今日は破りそう」とはっきりして、その行動が外れる。例: 2025-01-22 のパパの連絡で「惣菜＋家事を21時より後へ」は、知らないと +0.03、知ると +0.37（実際には破らなかった）。だから、知っているほうが差が小さくなることがある。値打ちを見るなら「制限なし」の行。", ""]
    for ev in CALLS:
        gr = {(r["goal"], r["column"], r["value"]): r for r in map(num, GR) if r["event"] == ev and r["limit"] == "1"}
        for g in G4:
            L += [f"### {EVJ[ev]}・{PJ[g]}（{UNIT[g]}）", "", "守る条件を増やさない選び方。「この区切りの1つ」は、区切りの中で平均がいちばん良い行動（中で選んで測ったので良く見える）。「全部で同じ」は、この連絡の全部で選んだ1つの行動の、この区切りでの平均。", "",
                  "| 分け方 | 値 | 場面の数 | この区切りの1つ | 平均 | 全部で同じ | 場面ごとの一番（平均／まん中） | 良くなる場面 |", "|---|---|--:|---|--:|--:|--:|--:|"]
            for c in dict.fromkeys(k[1] for k in gr):
                for v in sorted({k[2] for k in gr if k[1] == c}, key=lambda s: ("いつも" not in s, int(s[1:].split("〜")[0]) if s[:1] == "+" else WD.find(s) if s in WD else 0, "より前" not in s, s.zfill(8))):
                    r = gr[g, c, v]
                    L.append(f"| {CJ[c]} | {v} | {r['scenes']:.0f} | {ja(r['here'])} | {f(r['here_mean'], g)} | {f(r['same_mean'], g)} | {f(r['best_mean'], g)}／{f(r['best_median'], g)} | {pc(r['any_better'])} |")
            L.append("")


def main():
    L = ["# 台帳の続き: 続けた家・普通の平日・帰宅の連絡", "",
         "開発用の種11〜15 × 暦2025・2026 の10年、「よくある家族」。決まりは [計画の8章](../../homeos/計画_設定と評価_2026-12-16.md)の「台帳の続き」（回す前に書いた）。独身は [../outcomes_single/summary.md](../outcomes_single/summary.md)。", "",
         "- 差はどれも「今のまま」との差で、マイナスは良い向き。幅: 子どもとの時間15分、手作り0.5日、お金100円、夜の家事15分。",
         "- 家のモデルの帰宅の時刻は、曜日に関係なく毎日引き直している。帰宅の曜日ごとのくせは、ここには出ない。", ""]
    keep_md(L)
    days_md(L)
    calls_md(L)
    (DIR / "more.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print(len(L), "行")

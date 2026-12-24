"""実データの天気で、3つの家族の1年を「提案なし」と「Home OS」で比べる。ダミーの天気の結果と並べる。

  python -m homeos.compare_real_weather            # 3家族 × 実データ2年 × 予定の種3つ ＋ ダミー3つ → out/compare_real_weather.md・.csv
  python -m homeos.compare_real_weather --table-only
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import tempfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from .config import load_household
from .real_weather import PERIOD_JA, PERIODS, calib, days_of, load_real, quality, real_world
from .scenes import TITLES
from .world import DAY_AHEAD, World
from .year import day_table, run, summarize, write_csv

OUT = Path(__file__).resolve().parents[1] / "out"
HH = [("family", "ファミリー"), ("single", "独身"), ("elderly", "老夫婦")]
CALS = [("dummy", "ダミーの天気"), ("2025", "実データ 2025年"), ("2026", "実データ 2026年")]
ROWS = [("点数（日・小さいほど良い）", "score_day", ",.0f"), ("電気代（月・円）", "elec_yen_month", ",.0f"),
        ("食費（月・円）", "food_yen_month", ",.0f"), ("食品ロス（人・日・g）", "loss_g_person_day", ",.1f"),
        ("家事（日・分）", "chore_min_day", ",.1f"), ("洗濯物が濡れた日（年）", "wet_days", ",.0f")]


def one(job):
    hh, cal, seed = job
    if cal == "dummy":
        cfg = load_household(hh)
        w = World.generate(cfg, seed=seed)
    else:
        cfg = load_real(hh)
        w = real_world(cfg, cal, seed)
    r = {}
    for mode in ("baseline", "homeos"):
        h, log = run(cfg, w, mode, 365, daily=(mode == "homeos"), new_scenes=hh == "single")
        r[mode] = {**summarize(cfg, day_table(cfg, w, h.day_rows, log, mode)),
                   "log": [(e["day"], e["time"], e["scene"], e["action"]) for e in log]}
    r["weather"] = weather_stats(w)
    return job, r


def weather_stats(w):
    """その暦の天気のようす（昼＝8〜18時）。"""
    days = w.days[:365]
    s = Counter()
    for d in days:
        rain = any(d.rain[8:18])
        said5 = max(d.fc[300]["rain_p"][8:18]) >= 0.5
        said17 = max(d.fc[DAY_AHEAD]["rain_p"][8:18]) >= 0.5
        s["昼に雨"] += rain
        s["5時に雨と言った"] += said5
        s["見逃し"] += rain and not said5
        s["空振り"] += said5 and not rain
        s["前日17時の見逃し"] += rain and not said17
        s["前日17時の空振り"] += said17 and not rain
        s["雨の時間"] += sum(d.rain)
    return dict(s)


def f3(xs, fmt):
    return "／".join(format(x, fmt) for x in xs)


def avg(xs):
    xs = list(xs)
    return sum(xs) / len(xs)


def table(res, seeds):
    c = calib()
    g = lambda hh, cal, mode, k: [res[(hh, cal, s)][mode][k] for s in seeds]      # noqa: E731
    sl = "／".join(map(str, seeds))
    md = ["# 実データの天気で回した1年（3つの家族）", "",
          "起きた天気と日射は気象庁の観測（東京）、予報は前の日に実際に出ていた数値予報。家族の予定・食材・発熱は、今までどおり統計から作った乱数（ハイブリッド）。"
          f"家のシミュレーションであることは変わらない。「{sl}」は、家族の予定の種 seed {sl} の順。実データの年は、種を変えても天気は同じ。", "",
          "## どこまでが実データで、どこからが作りものか", "",
          "| 項目 | 実データ／作りもの | 中身 |", "|---|---|---|",
          "| 雨・日射・雲量（起きたこと） | **実データ（観測値）** | 気象庁「過去の気象データ」東京・1時間ごと。雨は1時間0.5mm以上（0.0mm のぱらつきは雨にしない [推測]） |",
          "| 太陽光の発電 | 実データから計算 | 観測した全天日射量を、南向き30度・5kW・係数0.73 [推測] の発電に直した。特定の家の発電の記録ではない |",
          "| 前日17時の予報 | **実データ（当時の予報）** | Open-Meteo Previous Runs API（気象庁のモデル）。13時より後の分は、まだ出ていない予報が混ざらないよう2日前の予報を使う |",
          "| 当日5時の予報 | **実データ（前日の予報をそのまま）** | 24時間以上前に計算を始めた予報だけ。実際の朝の予報より少し古い（控えめ） |",
          "| 当日10時・13時の予報 | 5時と同じ | 公開の実データがないので新しくしない |",
          "| 雨の確率 | 実データから計算 | 予報は雨量なので、2024年の「この雨量の予報のとき、本当に降った割合」で確率に直した。発表された降水確率ではない |",
          "| 降り出す30〜60分前の雨雲の知らせ | **作りもの** | 予報になかった雨は、降り出す時刻を必ず当てる。何時間続くかは、2024年の続きやすさの割合だけを見せる |",
          "| 帰宅・遅くなる連絡・発熱・飲み会・来客・特売・食材の傷み | **作りもの** | 統計と推測から作った乱数（今までどおり） |",
          "| 電気の使用量・料金 | 作りもの | 月ごとの統計の形と、架空の料金表。実際の気温とは連動しない |", "",
          "評価に使ったのは " + "、".join(PERIOD_JA.values()) + "。2025年12月の21日間は両方に入っている。確率の表などを決めたのは2024年だけ。"]
    head = "| | " + " | ".join(f"{ja} 提案なし | {ja} Home OS" for _, ja in CALS) + " |"
    for hh, name in HH:
        md += ["", f"## {name}", "", head, "|---|" + "--:|" * 6]
        for ja, k, fmt in ROWS + ([("発電（年・kWh）", "solar_kwh_year", ",.0f")] if hh == "family" else []):
            md.append(f"| {ja} | " + " | ".join(f3(g(hh, cal, m, k), fmt) for cal, _ in CALS for m in ("baseline", "homeos")) + " |")
        md += ["", "Home OS − 提案なし（−が良くなった分）:", "", "| | " + " | ".join(ja for _, ja in CALS) + " |", "|---|--:|--:|--:|"]
        for ja, k, fmt in ROWS:
            md.append(f"| {ja} | " + " | ".join(
                f3([b - a for a, b in zip(g(hh, cal, "baseline", k), g(hh, cal, "homeos", k))], "+" + fmt) for cal, _ in CALS) + " |")
    md += ["", "## 天気と予報はどう違ったか（昼 8〜18時）", "",
           "| | " + " | ".join(ja for _, ja in CALS) + " |", "|---|--:|--:|--:|"]
    for k in ("昼に雨", "5時に雨と言った", "見逃し", "空振り", "前日17時の見逃し", "前日17時の空振り", "雨の時間"):
        cell = [f3([res[("family", "dummy", s)]["weather"][k] for s in seeds], "d")] \
            + [str(res[("family", p, seeds[0])]["weather"][k]) for p in PERIODS]
        unit = "時間・年" if k == "雨の時間" else "日・年"
        md.append(f"| {k}（{unit}） | " + " | ".join(cell) + " |")
    q = {"2024（決めた年）": quality(days_of(dt.date(2024, 1, 1), 366)), **{k: quality(days_of(s, 365)) for k, s in PERIODS.items()}}
    md += ["", f"「雨と言った」は確率50%以上。見逃しと空振りは朝5時の予報で数えた。", "",
           "### 雨量の予報を確率に直した表（2024年で決めた）", "",
           f"前後{c['k']}時間の予報の雨量の最大を見て、前後{c['k']}時間のどこかで0.5mm以上降った割合。", "",
           "| 予報の雨量（mm/時） | " + " | ".join(
               f"{a:g}〜{b:g}未満" if b is not None else f"{a:g}以上" for a, b in zip(c["bins_mm"], c["bins_mm"][1:] + [None])) + " |",
           "|---|" + "--:|" * len(c["rain_p"]),
           "| 雨の確率 | " + " | ".join(f"{p:.0%}" for p in c["rain_p"]) + " |",
           "| 2024年の時間数 | " + " | ".join(f"{n:,}" for n in c["bin_n"]) + " |", "",
           "昼に降る確率（いちばん高い時間）の当たり具合。Brier は小さいほど良い。", "",
           "| 年 | 確率の平均 | 本当に降った日の割合 | Brier | 当たり（雨） | 見逃し | 空振り |", "|---|--:|--:|--:|--:|--:|--:|"]
    for k, v in q.items():
        md.append(f"| {k} | {v['p_mean']:.0%} | {v['rain_rate']:.0%} | {v['brier']} | {v['hit']}日 | {v['miss']}日 | {v['false_alarm']}日 |")
    # 場面
    md += ["", "## ファミリーで場面が起きた回数（年の平均）と、このまま以外を勧めた割合", "",
           "| 場面 | " + " | ".join(ja for _, ja in CALS) + " |", "|---|--:|--:|--:|"]
    for kind in ("rain", "battery", "daily", "late", "late_mama", "fever", "food_spoil", "food_sale"):
        cells = []
        for cal, _ in CALS:
            es = [e for s in seeds for e in res[("family", cal, s)]["homeos"]["log"] if e[2] == kind]
            ch = sum(1 for e in es if e[3] != "keep")
            cells.append(f"{len(es) / len(seeds):.0f}回・{ch / len(es):.0%}" if es else "0回")
        md.append(f"| {TITLES[kind]} | " + " | ".join(cells) + " |")
    rows = [{"household": hh, "calendar": cal, "seed": s, "mode": m, **{k: res[(hh, cal, s)][m][k] for _, k, _ in ROWS},
             "solar_kwh_year": res[(hh, cal, s)][m]["solar_kwh_year"]}
            for hh, _ in HH for cal, _ in CALS for s in seeds for m in ("baseline", "homeos")]
    write_csv(OUT / "compare_real_weather.csv", rows)
    return md


SOURCE = ["", "## 出典と規約", "",
          "- 気象庁「過去の気象データ検索」東京（https://www.data.jma.go.jp/stats/etrn/ ）を加工して作成。公共データ利用規約（第1.0版）。2026-12-15 取得。",
          "- Weather data by [Open-Meteo.com](https://open-meteo.com/)（Previous Runs API、jma_seamless。元は気象庁の数値予報モデル）。CC BY 4.0。雨の確率と発電に加工した。2026-12-15 取得。",
          "- ここに書いた予報・確率は、過去の予報を使ったシミュレーションの中の値で、これからの天気の予報ではない。"]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    ap.add_argument("--workers", type=int, default=min(8, os.cpu_count() or 1))
    ap.add_argument("--table-only", action="store_true")
    a = ap.parse_args(argv)
    cache = Path(tempfile.gettempdir()) / "homeos_compare_real.json"          # 表だけ作り直す用（リポジトリに置かない）
    if a.table_only:
        res = {tuple(k): v for k, v in json.loads(cache.read_text(encoding="utf-8"))}
    else:
        jobs = [(hh, cal, s) for hh, _ in HH for cal, _ in CALS for s in a.seeds]
        res = {}
        with ProcessPoolExecutor(a.workers) as ex:
            for job, r in ex.map(one, jobs):
                res[job] = r
                print(job, r["baseline"]["score_day"], "→", r["homeos"]["score_day"], flush=True)
        cache.write_text(json.dumps([[list(k), v] for k, v in res.items()], ensure_ascii=False), encoding="utf-8")
    md = table(res, a.seeds)
    note = OUT.parent / "homeos" / "compare_real_weather_notes.md"            # 結果を見て書いた読み方（人が読む文）
    if note.exists():
        md += ["", note.read_text(encoding="utf-8").strip()]
    md += SOURCE
    (OUT / "compare_real_weather.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md))


if __name__ == "__main__":
    main()

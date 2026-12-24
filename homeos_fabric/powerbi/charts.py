"""Power BI を使わない見せ方（Pro ライセンスが無いとき）: 1年の成績表と場面の記録をグラフにする。

  python powerbi/charts.py                     # 手元: lakehouse/upload/*.csv から → powerbi/png/*.png
  （Fabric の Python ノートブックでは DATA を /lakehouse/default/Files/homeos にして同じコードを動かす）

画面案（powerbi/画面案.md）の 1・2 ページと同じ中身。見せ方は審査の対象外なので、凝らずに読みやすさだけ。
"""
import csv
import sys
from collections import defaultdict
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

HERE = Path(__file__).resolve().parent
DATA = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE.parent / "lakehouse" / "upload"
PNG = HERE / "png"
for f in ("Yu Gothic", "Meiryo", "Noto Sans CJK JP", "IPAexGothic"):
    if any(f == x.name for x in matplotlib.font_manager.fontManager.ttflist):
        plt.rcParams["font.family"] = f
        break
GRAY, BLUE, IDEAL = "#9aa0a6", "#1a73e8", "#34a853"
HH_JA = {"family": "ファミリー", "single": "独身", "elderly": "老夫婦"}


def read(name):
    with open(DATA / f"{name}.csv", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def monthly(daily, seed, mode, col):
    acc = defaultdict(list)
    for r in daily:
        if r["household"] == "family" and r["seed"] == str(seed) and r["mode"] == mode:
            acc[r["date"][:7]].append(float(r[col]))
    return {m: sum(v) / len(v) for m, v in sorted(acc.items())}


def page1_year(daily, seed=1):
    """1年の成績表: 月ごとの捨てる食材（人・日）と食費（日）。今までどおり／Home OS／理想。"""
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.2))
    for ax, col, unit, ideal_col in ((axes[0], "loss_g_person", "g/人・日", None),
                                     (axes[1], "food_yen", "円/日", "ideal_food_yen")):
        b = monthly(daily, seed, "baseline", col)
        h = monthly(daily, seed, "homeos", col)
        xs = [m[5:] + "月" for m in b]
        ax.plot(xs, list(b.values()), color=GRAY, lw=2, marker="o", label="今までどおり")
        ax.plot(xs, list(h.values()), color=BLUE, lw=2.5, marker="o", label="Home OS")
        ideal = 45 if col == "loss_g_person" else float(next(r for r in daily if r["household"] == "family"
                                                              and r["mode"] == "homeos")[ideal_col])
        ax.axhline(ideal, color=IDEAL, ls="--", lw=1.5, label="理想")
        ax.set_ylabel(unit)
        ax.spines[["top", "right"]].set_visible(False)
        ax.grid(axis="y", alpha=0.3)
    axes[0].set_title("捨てる食材（月ごとの平均）")
    axes[1].set_title("食費（月ごとの1日平均）")
    axes[1].legend(frameon=False, loc="upper right")
    fig.suptitle(f"1年の成績表（ファミリー・暦 seed {seed}・同じ天気と出来事で比べた）", x=0.01, ha="left")
    fig.tight_layout()
    return fig


def page1_summary(summary):
    """4つの暮らし方の点数（日）を暦ごとに並べる（ファミリー）。"""
    summary = [r for r in summary if r["household"] == "family"]
    order = ["baseline", "careful", "homeos", "careful_homeos"]
    names = {r["mode"]: r["mode_ja"] for r in summary}
    seeds = sorted({r["seed"] for r in summary})
    fig, ax = plt.subplots(figsize=(8, 3.6))
    w = 0.2
    colors = [GRAY, "#c5c9cd", BLUE, "#0b4cb4"]
    for i, m in enumerate(order):
        ys = [float(next(r["score_day"] for r in summary if r["seed"] == s and r["mode"] == m)) for s in seeds]
        ax.bar([j + (i - 1.5) * w for j in range(len(seeds))], ys, w, color=colors[i], label=names.get(m, m))
    ax.set_xticks(range(len(seeds)), [f"seed {s}" for s in seeds])
    ax.set_ylim(8400, 9000)
    ax.set_ylabel("点数/日（小さいほど良い）")
    ax.legend(frameon=False, ncol=4, fontsize=8, loc="upper center", bbox_to_anchor=(0.5, 1.15))
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    return fig


def page2_scenes(scenes, seed=1, household="family"):
    """場面の記録: 場面ごとに、勧めで段取りを変えた回数と、そのままでよかった回数。"""
    cnt = defaultdict(lambda: [0, 0])
    for r in scenes:
        if r["household"] == household and r["seed"] == str(seed) and r["mode"] == "homeos" and r["no"] != "0":
            cnt[r["scene_ja"]][0 if r["action"] != "keep" else 1] += 1
    items = sorted(cnt.items(), key=lambda kv: -sum(kv[1]))
    fig, ax = plt.subplots(figsize=(8, 3.6))
    ys = range(len(items))
    ax.barh(ys, [v[0] for _, v in items], color=BLUE, label="段取りを変えた")
    ax.barh(ys, [v[1] for _, v in items], left=[v[0] for _, v in items], color=GRAY, label="このままで大丈夫")
    ax.set_yticks(ys, [k for k, _ in items])
    ax.invert_yaxis()
    ax.set_xlabel("回/年")
    ax.set_title(f"あるある場面の記録（{HH_JA[household]}・seed {seed}・1年）", loc="left")
    ax.legend(frameon=False, loc="lower right")
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    return fig


def page1_households(summary):
    """3つの家族で、捨てる食材（人・日）と点数の変わり方を並べる（暦3つの平均）。"""
    fig, axes = plt.subplots(1, 2, figsize=(11, 3.8))
    hhs = [h for h in HH_JA if any(r["household"] == h for r in summary)]
    for ax, col, title in ((axes[0], "loss_g_person_day", "捨てる食材（g/人・日）"),
                           (axes[1], "score_day", "点数の変わり方（Home OS−今までどおり、%）")):
        for i, hh in enumerate(hhs):
            def avg(mode):
                v = [float(r[col]) for r in summary if r["household"] == hh and r["mode"] == mode]
                return sum(v) / len(v)
            b, h = avg("baseline"), avg("homeos")
            if col == "score_day":
                ax.bar(i, (h - b) / b * 100, 0.5, color=BLUE)
                ax.text(i, (h - b) / b * 100, f"{(h - b) / b * 100:.1f}%", ha="center", va="top", fontsize=9)
            else:
                ax.bar(i - 0.15, b, 0.3, color=GRAY, label="今までどおり" if i == 0 else None)
                ax.bar(i + 0.15, h, 0.3, color=BLUE, label="Home OS" if i == 0 else None)
        ax.set_xticks(range(len(hhs)), [HH_JA[h] for h in hhs])
        ax.set_title(title, loc="left")
        ax.spines[["top", "right"]].set_visible(False)
        ax.axhline(0, color="#555", lw=0.8)
    axes[0].axhline(45, color=IDEAL, ls="--", lw=1.5, label="理想（45g）")
    axes[0].legend(frameon=False, fontsize=8)
    fig.suptitle("3つの家族（同じ仕組み・同じ暦、暦3つの平均）", x=0.01, ha="left")
    fig.tight_layout()
    return fig


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    PNG.mkdir(exist_ok=True)
    daily, summary, scenes = read("daily"), read("summary"), read("scenes")
    for name, fig in (("1_year_seed1", page1_year(daily)), ("1_score_4modes", page1_summary(summary)),
                      ("1_households", page1_households(summary)),
                      ("2_scenes_seed1", page2_scenes(scenes)),
                      ("2_scenes_single_seed1", page2_scenes(scenes, household="single")),
                      ("2_scenes_elderly_seed1", page2_scenes(scenes, household="elderly"))):
        p = PNG / f"{name}.png"
        fig.savefig(p, dpi=150)
        print(p)


if __name__ == "__main__":
    main()

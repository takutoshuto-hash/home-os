"""A・B・C・D・O を同じ天気の日で比べる。

  python compare.py --days 100          # 集計
  python compare.py --show 3            # seed 3 の1日の動き（D）を表示
"""
import argparse
import sys
from collections import defaultdict

sys.stdout.reconfigure(encoding="utf-8")
from multiprocessing import Pool  # noqa: E402

from homeos_small.loop import run_day  # noqa: E402


def _job(args):
    seed, pol, use_cal = args
    import homeos_small.engine as E
    E.USE_CALIBRATION = use_cal
    return run_day(seed, pol)


def hm(m):
    return f"{m // 60:02d}:{m % 60:02d}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=60)
    ap.add_argument("--start", type=int, default=0)
    ap.add_argument("--show", type=int)
    ap.add_argument("--policies", default="ABCNDO")
    ap.add_argument("--nocal", action="store_true", help="予報の当たり具合の学習を使わない")
    a = ap.parse_args()

    if a.show is not None:
        for pol in a.policies:
            r = run_day(a.show, pol, verbose=True)
            print(f"== seed {a.show} / {pol} / {r['day_type']}: 点数 {r['score']:.0f}"
                  f"（電気代 {r['cost_yen']:.0f}円・手間 {r['chore_min']:.0f}分・濡れ {r['got_wet']}・未完 {r['unfinished']}）")
            for m, why, text, changed, top3 in r.get("trace", []):
                print(f"  {hm(m)} {why} → {text}{'（変更）' if changed else ''}  候補上位 {top3}")
            for m, kind, why in r.get("skips", []):
                print(f"  {hm(m)} 待ち時間中のため見送り: {why}")
        return

    rows = defaultdict(list)
    by_type = defaultdict(lambda: defaultdict(list))
    jobs = [(seed, pol, not a.nocal) for seed in range(a.start, a.start + a.days) for pol in a.policies]
    with Pool() as pool:
        results = pool.map(_job, jobs, chunksize=4)
    for r in results:
        rows[r["policy"]].append(r)
        by_type[r["day_type"]][r["policy"]].append(r["score"])

    print(f"{a.days} 日（seed {a.start}〜）。点数＝その日の電気代＋手間×3円＋乾燥機を使ったら40円＋乾かなければ500円（小さいほど良い）")
    print("暮らし方 | 点数 | 電気代 | 手間(分) | 濡れた日 | 乾かず | 計算回数 | 計画変更 | 計算の最長(ms)")
    for pol in a.policies:
        rs = rows[pol]
        n = len(rs)
        print(f"{pol} | {sum(r['score'] for r in rs)/n:.0f} | {sum(r['cost_yen'] for r in rs)/n:.0f}"
              f" | {sum(r['chore_min'] for r in rs)/n:.1f} | {sum(r['got_wet'] for r in rs)}"
              f" | {sum(r['unfinished'] for r in rs)} | {sum(r['runs'] for r in rs)/n:.2f}"
              f" | {sum(r['changes'] for r in rs)/n:.2f} | {max(r['max_compute_ms'] for r in rs)}")
    print("\n天気の型ごとの平均点数")
    for t, d in sorted(by_type.items()):
        n = len(next(iter(d.values())))
        print(f"  {t:15s} ({n:3d}日): " + "  ".join(f"{p} {sum(v)/len(v):.0f}" for p, v in d.items()))
    for base in ("C", "N"):
        if base in rows and "D" in rows:
            diffs = [c["score"] - d["score"] for c, d in zip(rows[base], rows["D"])]
            better = sum(x > 1 for x in diffs)
            worse = sum(x < -1 for x in diffs)
            print(f"{base} と D の差：D が良い日 {better}・悪い日 {worse}・同じ {len(diffs)-better-worse}"
                  f"・平均 {sum(diffs)/len(diffs):.1f}点")
            if base == "N":
                print("  D が悪かった日の seed:", [r["seed"] for r, x in zip(rows["D"], diffs) if x < -1][:10])
                print("  D が良かった日の seed:", [r["seed"] for r, x in zip(rows["D"], diffs) if x > 1][:10])


if __name__ == "__main__":
    main()

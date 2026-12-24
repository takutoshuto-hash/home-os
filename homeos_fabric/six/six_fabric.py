"""6つの家（homeos/explore/six_homes.py）の1年を、Fabric のノートブックで回して、手元の本番と同じ数かを確かめる。

新しい計算は足さない。ノートブックの中で動くのは、本番を回した版（ENGINE）の six_homes.life そのもの。
  python six/six_fabric.py deploy small        # 4人家族の A・B・C・D（1時間1,000円）・E・F を、種21・暦2025だけ
  python six/six_fabric.py deploy all          # 本番の 270本（3つの家族・種21〜25・暦2025と2026）
  python six/six_fabric.py run                 # 動かして終わるまで待つ（試用の容量のときだけ）
  python six/six_fabric.py compare <RUN>       # Lakehouse の結果を取ってきて、手元の本番（_cache）と1つずつ比べる
  python six/six_fabric.py link                # Lakehouse の表を Eventhouse の外部表にして、A との差を KQL で出す

ノートブック nb_homeos_six が書くもの（どれも lh_homeos、ほかの表には触らない）:
  Files/six_homes/<RUN>/<番号>.json.gz       1本ごとの結果（週・日・出来事と勧め）。比べるのに使う
  表 six_days_family・six_days_single・six_days_elderly   1日ごとの記録
  表 six_log_family・six_log_single・six_log_elderly      出来事と勧め（見込みの円・分）
  表 six_years                                1本＝1行（1週間あたり）
  表 six_vs_a                                 A（今までどおり）との差（時間・お金。1週間あたり）
"""
import base64
import gzip
import json
import math
from collections import Counter
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent                                   # homeos_fabric
FC = ROOT.parent                                     # fabric-contest
sys.path.insert(0, str(ROOT))
import fabric_items as fi  # noqa: E402

ENGINE = "00720daea52b1ec9ba2696c5a451cd41910cf740"  # 6つの家の本番を回した版（out/six_homes/info.json の commit。c6dfc6f の記録の欄を含む）
NB = "nb_homeos_six"
VCORES = 16
SMALL = ("A 今までどおり", "B 別々に良くする", "C 家全体（1時間1,000円）", "D 家全体＋選び直す（1時間1,000円）",
         "E 時間だけ（選び直す）", "E 時間だけ（習慣だけ）", "F お金だけ（選び直す）", "F お金だけ（習慣だけ）")


BUNDLE = HERE.parent / "engine" / ENGINE[:7]   # 同梱した版（engine/bundle.py）。git の履歴が無くても動く


def packed() -> dict:
    """ENGINE の版のファイル（同梱した engine/00720da。作業中のものは使わない）。名前 → gzip＋base64。"""
    sys.path.insert(0, str(BUNDLE.parent))
    import bundle
    assert bundle.check() == 0, "同梱したエンジンが MANIFEST と違う"
    return {n: base64.b64encode(gzip.compress((BUNDLE / n).read_bytes(), mtime=0)).decode() for n in bundle.files()}


MAIN = r'''
import gzip, json, os, time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import pandas as pd
import notebookutils
from deltalake import write_deltalake
from explore import six_homes as S

def jobs_for(mode):
    out = []
    Y = [("2025", 21)] if mode == "small" else [(c, s) for c in S.CALS for s in S.FINAL]
    for kind in (("family",) if mode == "small" else S.KINDS):
        for nm, (hb, rule) in S.homes(kind).items():
            if mode == "small" and nm not in SMALL:
                continue
            for y in Y:
                out.append({"household": kind, "home": nm, "calendar": y[0], "seed": y[1], "job": S.J(kind, y, hb, rule, 365, True)})
    return out

def one(job):
    t0 = time.perf_counter()
    r = S.life(job)
    r["sec"] = round(time.perf_counter() - t0, 1)
    return r

J = jobs_for(MODE)
J.sort(key=lambda x: (-bool(x["job"].get("rule")), -(x["household"] == "family")))       # 重いものを先に（本番と同じ）
out = f"/lakehouse/default/Files/six_homes/{RUN}"
os.makedirs(out, exist_ok=True)
print("jobs", len(J), "cpu", os.cpu_count(), flush=True)
t0, days, logs, years = time.time(), {}, {}, []
with ProcessPoolExecutor(os.cpu_count()) as ex:
    for i, (x, r) in enumerate(zip(J, ex.map(one, [x["job"] for x in J])), 1):
        key = {k: x[k] for k in ("household", "home", "calendar", "seed")}
        with gzip.open(f"{out}/{i:03d}.json.gz", "wt", encoding="utf-8") as f:
            json.dump({**key, "engine": ENGINE, "jid": S.jid(x["job"]), **r}, f, ensure_ascii=False)
        days.setdefault(x["household"], []).extend({**key, "engine": ENGINE, "run": RUN, **d} for d in r["days"])
        logs.setdefault(x["household"], []).extend({**key, "engine": ENGINE, "run": RUN, **e} for e in r["log"])
        a = S.agg([r])
        years.append({**key, "engine": ENGINE, "run": RUN, "weeks": a["weeks"], "time": a["time"], "food": a["food"], "elec": a["elec"],
                      "paid": a["paid"], "loss_g": a["loss_g"], "broken": a["broken"], "stock": a["stock"], "compute_s": r["sec"]})
        if i % 10 == 0 or i == len(J):
            print(i, "/", len(J), round(time.time() - t0), "秒", flush=True)
wall = round(time.time() - t0)

BASE = f"abfss://{WS}@onelake.dfs.fabric.microsoft.com/{LH}/Tables/dbo"
OPT = {"bearer_token": notebookutils.credentials.getToken("storage"), "use_fabric_endpoint": "true"}
def put(name, df):
    for c in df.columns:
        if df[c].dtype == object:
            df[c] = df[c].map(lambda v: None if v is None or v != v else str(v)).astype("string")
    write_deltalake(f"{BASE}/{name}", df, mode="overwrite", schema_mode="overwrite", storage_options=OPT)
    print(name, len(df), flush=True)

for kind, rows in days.items():
    put(f"six_days_{kind}", pd.DataFrame(rows))
for kind, rows in logs.items():                       # 出来事と勧め（見込みの円・分。ダッシュボードの答え合わせが読む）
    put(f"six_log_{kind}", pd.DataFrame(rows))
Y = pd.DataFrame(years)
put("six_years", Y.copy())
A = Y[Y["home"] == "A 今までどおり"].set_index(["household", "calendar", "seed"])
V = Y.join(A[["time", "paid", "food", "elec", "loss_g"]], on=["household", "calendar", "seed"], rsuffix="_A")
for c in ("time", "paid", "food", "elec", "loss_g"):
    V[f"d_{c}"] = V[c] - V[f"{c}_A"]
V = V.groupby(["household", "home"], sort=False).agg(years=("seed", "size"), time=("time", "mean"), paid=("paid", "mean"), broken=("broken", "mean"),
        d_time=("d_time", "mean"), d_paid=("d_paid", "mean"), d_food=("d_food", "mean"), d_elec=("d_elec", "mean"), d_loss_g=("d_loss_g", "mean")).reset_index()
V["engine"], V["run"] = ENGINE, RUN
put("six_vs_a", V)
info = {"run": RUN, "mode": MODE, "engine": ENGINE, "jobs": len(J), "cpu": os.cpu_count(), "wall_s": wall, "cpu_s": round(sum(y["compute_s"] for y in years))}
json.dump(info, open(f"{out}/info.json", "w"), ensure_ascii=False)
print(json.dumps(info, ensure_ascii=False))
print(V[["household", "home", "years", "d_time", "d_paid"]].round(1).to_string())
'''


def cells(mode, run):
    setup = ("# 本番を回した版の homeos と six_homes、天気のデータを /tmp/six に書き出す（six/six_fabric.py が作ったセル）\n"
             "import base64, gzip, os, sys\n"
             "FILES = " + json.dumps(packed()) + "\n"
             "for n, b in FILES.items():\n"
             "    p = '/tmp/six/' + n\n"
             "    os.makedirs(os.path.dirname(p), exist_ok=True)\n"
             "    open(p, 'wb').write(gzip.decompress(base64.b64decode(b)))\n"
             "sys.path.insert(0, '/tmp/six/homeos')\n"
             "print('files:', len(FILES))\n")
    params = (f"MODE = {mode!r}\nRUN = {run!r}\nENGINE = {ENGINE!r}\nSMALL = {SMALL!r}\n"
              f"WS = {fi.ft.workspace_id()!r}\nLH = {fi.find('Lakehouse', 'lh_homeos')!r}\n")
    return [f'%%configure -f\n{{"vCores": {VCORES}}}', setup, params, MAIN]


def deploy(mode):
    run = f"{mode}-{time.strftime('%m%d%H%M')}"
    nb = fi.python_notebook(cells(mode, run))
    fi.deploy("Notebook", "notebooks", NB, [fi.part("notebook-content.ipynb", nb)], "ipynb")
    (HERE / "last_run.txt").write_text(run, encoding="utf-8")
    print("RUN", run)


def onelake(path):
    from fabric_auth import credential
    tok = credential().get_token("https://storage.azure.com/.default").token
    import requests
    url = f"https://onelake.dfs.fabric.microsoft.com/{fi.ft.workspace_id()}/{fi.find('Lakehouse', 'lh_homeos')}/Files/{path}"
    r = requests.get(url, headers={"Authorization": f"Bearer {tok}", "x-ms-version": "2023-11-03"}, timeout=120)
    r.raise_for_status()
    return r.content


def norm(x):
    return json.loads(json.dumps(x, ensure_ascii=False))


ROUNDED = {"cloud_mean": 0.001, "stock_yen": 0.1, "exp_d_yen": 0.01, "exp_d_time": 0.01}     # 記録で丸めてある欄と、その単位


def close(a, b, k=""):
    """数は、最後の桁（相対1e-9）までの違いを同じとみなす。Windows と Linux で sin・cos などの最後の1桁が違うため。
    丸めてある欄（ROUNDED）は、元の値の最後の桁の違いが丸めの境目にかかると1単位ずれるので、1単位までを同じとみなす。
    「;」でつないだ欄（1日の勧めの見込み）は、1つずつ比べる。"""
    if isinstance(a, str) and isinstance(b, str) and k in ROUNDED and a != b:
        x, y = a.split(";"), b.split(";")
        return len(x) == len(y) and all(close(float(p) if p else p, float(q) if q else q, k) for p, q in zip(x, y))
    if isinstance(a, bool) or isinstance(b, bool) or not isinstance(a, (int, float)) or not isinstance(b, (int, float)):
        return a == b
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9) or abs(a - b) <= ROUNDED.get(k, 0) * 1.0001


def diff_rows(A, B):
    """[{..}] 同士。(欄ごとの、最後の桁だけの違いの数, 本当に違う数)"""
    tiny, real = Counter(), Counter()
    if len(A) != len(B):
        real["行の数"] += 1
    for a, b in zip(A, B):
        for k in set(a) | set(b):
            x, y = a.get(k, "<無>"), b.get(k, "<無>")
            if x != y:
                (tiny if close(x, y, k) else real)[k] += 1
    return tiny, real


def compare(run):
    sys.path.insert(0, str(BUNDLE / "homeos"))     # 同梱した版で手元の結果を出す（手元の計算は engine/00720da/homeos/out/six_homes/_cache に残る）
    from explore import six_homes as S
    S.CACHE.mkdir(parents=True, exist_ok=True)      # 写し（git の外）には _cache が無い。six_homes は作らずに書くので、先に作る
    info = json.loads(onelake(f"six_homes/{run}/info.json"))
    print(json.dumps(info, ensure_ascii=False))
    assert info["engine"] == ENGINE
    rows, bad = [], 0
    for i in range(1, info["jobs"] + 1):
        f = json.loads(gzip.decompress(onelake(f"six_homes/{run}/{i:03d}.json.gz")))
        job = next(j for j in [S.J(f["household"], (f["calendar"], f["seed"]), hb, rule, 365, True) for nm, (hb, rule) in S.homes(f["household"]).items() if nm == f["home"]])
        assert S.jid(job) == f["jid"]
        loc = norm(S.run1(job))                     # 手元の本番の結果（out/six_homes/_cache。無ければ手元で計算）
        exact = {k: loc[k] == f[k] for k in ("weeks", "days", "log", "stock", "a", "b")}
        tw, rw = diff_rows(f["weeks"], loc["weeks"])
        td, rd = diff_rows(f["days"], loc["days"])
        tl, rl = diff_rows(f["log"], loc["log"])
        same = {"weeks": not rw, "days": not rd, "log": not rl, "stock": close(f["stock"], loc["stock"]), "a": exact["a"], "b": exact["b"]}
        tot = {k: (round(sum(w[k] for w in f["weeks"]), 6), round(sum(w[k] for w in loc["weeks"]), 6)) for k in ("time", "food", "elec", "loss_g", "broken")}
        ok = all(same.values())
        bad += not ok
        rows.append({"household": f["household"], "home": f["home"], "calendar": f["calendar"], "seed": f["seed"], "same": ok,
                     **{f"same_{k}": v for k, v in same.items()}, **{f"{k}_fabric": v[0] for k, v in tot.items()}, **{f"{k}_local": v[1] for k, v in tot.items()},
                     "exact": all(exact.values()), "last_digit_only": {**{f"week.{k}": v for k, v in tw.items()}, **{f"day.{k}": v for k, v in td.items()}, **{f"log.{k}": v for k, v in tl.items()}},
                     "real_diff": {**{f"week.{k}": v for k, v in rw.items()}, **{f"day.{k}": v for k, v in rd.items()}, **{f"log.{k}": v for k, v in rl.items()}},
                     "days": len(f["days"]), "scenes": len(f["log"]), "sec_fabric": f["sec"], "sec_local": loc.get("sec")})
        print(("同じ" if ok else "違う"), ("（完全に同じ）" if all(exact.values()) else "（最後の桁だけ違う）") if ok else rw + rd + rl, f["household"], f["home"], f["calendar"], f["seed"],
              " ".join(f"{k} {v[0]}" + ("" if v[0] == v[1] else f"≠{v[1]}") for k, v in tot.items()), flush=True)
    out = HERE / "results" / f"compare_{run}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({"info": info, "rows": rows, "same": len(rows) - bad, "of": len(rows)}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"同じ {len(rows) - bad}/{len(rows)} → {out}")
    return bad


def link():
    """Lakehouse の表を、Eventhouse の外部表（同じ名前）にして、KQL で A との差を出す（写しは作らない）。"""
    ws, lh = fi.ft.workspace_id(), fi.find("Lakehouse", "lh_homeos")
    names = [n for n in ("six_vs_a", "six_years", "six_days_family", "six_days_single", "six_days_elderly", "six_log_family", "six_log_single", "six_log_elderly")]
    for n in names:
        try:
            fi.ft.kql(f".create-or-alter external table {n} kind=delta (h@'https://onelake.dfs.fabric.microsoft.com/{ws}/{lh}/Tables/dbo/{n};impersonate')")
        except Exception:                  # 小さい版（4人家族だけ）では、独身・老夫婦の表は無い
            print(n, "Lakehouse に無いので、つながない")
            continue
        print(n, fi.ft.kql(f"external_table('{n}') | count")[1][0][0], "行")
    for r in fi.ft.kql("external_table('six_vs_a') | project household, home, years, t=round(['time'],1), yen=round(paid,0), d_time=round(d_time,1), d_yen=round(d_paid,0), broken=round(broken,3)")[1]:
        print(" ", r)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    what = sys.argv[1]
    if what == "deploy":
        deploy(sys.argv[2])
    elif what == "run":
        print(fi.run_notebook(fi.find("Notebook", NB), limit=int(sys.argv[2]) if len(sys.argv) > 2 else 3600).get("status"))
    elif what == "link":
        link()
    elif what == "compare":
        sys.exit(1 if compare(sys.argv[2] if len(sys.argv) > 2 else (HERE / "last_run.txt").read_text(encoding="utf-8")) else 0)

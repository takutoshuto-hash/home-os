"""秒数の集計。まん中・遅いほうの5%・最大・回数を、いつも同じ決まりで出す。除いたものは、1件ずつ理由と秒数を並べる。

  python live_clock/seconds.py                  # 本物の時計の実行（-clock-）を全部
  python live_clock/seconds.py <実行の名前>      # 1つだけ

測るもの
  A 押す → 勧めが表に入る … Fabric の側（Eventstream → Eventhouse → 家 → 司令塔 → 表）
  B 押す → 勧めが画面に出る … A ＋ ボタンの画面。押した時刻も出た時刻も同じ PC の時計
  C 変化を送る → 勧めが表に入る … ボタン以外（予報など）もふくむ全部の勧め
除いてよい理由は、EXCLUDE の4つと「司令塔がその実行を見つける前」（C だけ）。理由の付かない遅れは、どんなに遅くても数に残す（Fabric の側の遅れとして数える）。
A は、押した時刻が PC、表の時刻が Fabric の時計なので、2つの時計のずれ（0.2秒ほど）をふくむ。
"""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fabric_items as fi  # noqa: E402

EXCLUDE = {
    "quota": "5分に4回の枠を超えて、次の5分まで待った（家が5分刻みのための限界。直していない）",
    "stopped": "家をわざと止めている間に押した",
    "bug_time": "時刻の割り当ての間違い（12/15 15:50 に直した）",
    "bug_screen": "裏に回ったブラウザが画面の確認を間引いた（12/15 16:03 に直した）。B だけ除き、A には残す",
}
# 直す前の作りで測ったもの。どれも 12/15 に1回ずつ原因を確かめた
KNOWN = {"press-20fe8bfbf174": None, "press-8c1f01c4aba1": "bug_time", "press-f40642390a74": "bug_screen",
         "press-3a99d2e319c3": "bug_screen", "press-de572bb292a3": "bug_screen"}


def stats(xs):
    """まん中・遅いほうの5%（95%の回がこの秒数までに終わる。近い順位の実測値）・最大・回数。"""
    xs = sorted(xs)
    n = len(xs)
    if not n:
        return "0回"
    mid = xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2
    p95 = xs[-(-95 * n // 100) - 1]
    few = "（20回に満たないので、遅いほうの5%は最大と同じ）" if n < 20 else ""
    return f"まん中 {mid:.1f}秒　遅いほうの5% {p95:.1f}秒　最大 {xs[-1]:.1f}秒　{n}回{few}"


def border(t):
    return t.replace(minute=t.minute // 5 * 5, second=0, microsecond=0)


def reason(p, results, beats):
    """除く理由。なければ None（数に残す）。"""
    if p["id"] in KNOWN:
        return KNOWN[p["id"]]
    if p["received"] and border(p["received"]) > border(p["pressed"]):
        used = [r for r in results if r["run"] == p["run"] and border(r["received"]) == border(p["pressed"]) and r["took"]]
        if len(used) >= 4:
            return "quota"
    if beats and p["received"]:
        # 家の印（1分ごと）が、押してから受け取るまでの間に2分以上途切れていた
        around = sorted([b for b in beats if p["pressed"] - timedelta(minutes=5) < b < p["received"] + timedelta(minutes=2)])
        gaps = [(a, b) for a, b in zip(around, around[1:]) if b - a > timedelta(minutes=2)]
        if any(a < p["received"] and p["pressed"] < b for a, b in gaps):
            return "stopped"
    return None


def load(run=None):
    """押したボタンを、画面の記録がないものもふくめて全部（もとは Eventstream に届いたイベント）。"""
    w = f"run_id == '{run}'" if run else "run_id has '-clock-'"
    q = f"""events | where {w} and event_type == 'button_pressed' | summarize take_any(run_id, payload, ingested_at) by event_id
        | project press_id = event_id, run_id, button = tostring(payload.button), pressed = todatetime(ingested_at)
        | join kind=leftouter (events | where {w} and event_type == 'button_result' | summarize take_any(payload) by event_id
            | project press_id = tostring(payload.press_id), received = todatetime(payload.received_utc), ok = tobool(payload.ok), trig = tostring(payload.trigger_event_id)) on press_id
        | join kind=leftouter (recommendations_live | where {w} | summarize written = min(written_utc) by trig = trigger_event_id | where isnotempty(trig)) on trig
        | join kind=leftouter (button_log | summarize shown = min(shown_utc) by press_id) on press_id
        | project press_id, run_id, button, pressed, received, ok, trig, written, shown | order by pressed asc"""
    keys = ("id", "run", "button", "pressed", "received", "ok", "trig", "written", "shown")
    ps = [dict(zip(keys, r)) for r in fi.ft.kql(q)[1]]
    beats = [r[0] for r in fi.ft.kql("home_log | where log_kind == 'beat' | project at_utc")[1]]
    results = [{"run": p["run"], "received": p["received"], "took": bool(p["trig"])} for p in ps if p["received"]]
    for p in ps:
        p["why"] = reason(p, results, beats)
        p["A"] = (p["written"] - p["pressed"]).total_seconds() if p["written"] else None
        p["B"] = (p["shown"] - p["pressed"]).total_seconds() if p["shown"] else None
    c = fi.ft.kql(f"recommendations_live | where {w} and isnotempty(trigger_sent_utc) | project run_id, trigger_sent_utc, s = (written_utc - trigger_sent_utc) / 1s")[1]
    up = dict(fi.ft.kql("controller_log | where log_kind in ('run', 'resume') | summarize min(at_utc) by detail")[1])     # 司令塔がその実行を見つけた時刻
    c = [(x, run in up and t < up[run]) for run, t, x in c]
    return ps, c


def report(run=None) -> str:
    ps, c = load(run)
    rec = [p for p in ps if p["ok"] and p["written"]]
    a = [p for p in rec if p["why"] in (None, "bug_screen")]
    b = [p for p in rec if p["why"] is None and p["B"] is not None]
    out = [f"押した回数 {len(ps)}回（{', '.join(sorted({p['run'] for p in ps}))}）", "",
           f"A 押す → 表に入る　　: {stats([p['A'] for p in a])}",
           f"B 押す → 画面に出る　: {stats([p['B'] for p in b])}",
           f"C 変化を送る → 表に入る: {stats([x for x, before in c if not before])}", "",
           f"何も除かないと: A {stats([p['A'] for p in rec])}", f"　　　　　　　　B {stats([p['B'] for p in rec if p['B'] is not None])}", "", "除いたもの"]
    for k, text in EXCLUDE.items():
        x = [p for p in rec if p["why"] == k]
        out.append(f"  {len(x)}回　{text}")
        out += [f"      {p['pressed'] + timedelta(hours=9):%m-%d %H:%M:%S} {p['button']}　A {p['A']:.1f}秒　B " + (f"{p['B']:.1f}秒" if p["B"] is not None else "記録なし") for p in x]
    first = [x for x, before in c if before]
    out.append(f"  {len(first)}回　司令塔がその実行を見つける前に送った変化（C だけ除く。実行の始まりに1回だけ起きる）" + "".join(f"　C {x:.1f}秒" for x in first))
    no = [p for p in ps if p["ok"] is False]
    out.append(f"  {len(no)}回　勧めがない返事（今は押せない、など）。返事まで: {stats([p['B'] for p in no if p['B'] is not None])}")
    nb = [p for p in rec if p["why"] is None and p["B"] is None]
    out.append(f"  {len(nb)}回　画面に出た時刻の記録がない（B だけ除き、A には残す）" + "".join(f"　A {p['A']:.1f}秒" for p in nb))
    lost = [p for p in ps if p["ok"] is None or p["ok"] and not p["written"]]
    out.append(f"  {len(lost)}回　勧めも返事も返らなかった" + "".join(f"　{p['id']}" for p in lost))
    assert len(ps) == len(rec) + len(no) + len(lost)
    return "\n".join(out)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print(report(sys.argv[1] if len(sys.argv) > 1 else None))

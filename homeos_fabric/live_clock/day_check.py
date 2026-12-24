"""本物の時計の家が、止まらずに1日動いたか。気をつける所を1つずつ見る。

  python live_clock/day_check.py [実行の名前]        # 省くと、いちばん新しい本物の時計の実行
"""
import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fabric_items as fi  # noqa: E402

J = "9h"


def q(s):
    return fi.ft.kql(s)[1]


def main(run):
    run = run or q("events | where run_id has '-clock-' | summarize arg_max(ingestion_time(), run_id)")[0][1]
    w = f"run_id == '{run}'"
    a, b, n, u = q(f"events | where {w} | summarize min(ingestion_time()) + {J}, max(ingestion_time()) + {J}, count(), dcount(event_id)")[0]
    since = f"at_utc >= datetime({(a - dt.timedelta(hours=9, minutes=1)).isoformat()}) and at_utc <= datetime({(b - dt.timedelta(hours=9) + dt.timedelta(minutes=40)).isoformat()})"
    print(f"{run}　{a:%m-%d %H:%M} ～ {b:%m-%d %H:%M}（イベント {n}件、番号の重なり {n - u}件）")
    print("\n1分ごとの印（2分以上の途切れ）")
    for t, name in (("home_log", "家"), ("controller_log", "司令塔")):
        r = q(f"{t} | where {since} and log_kind == 'beat' | order by at_utc asc | extend gap = (at_utc - prev(at_utc)) / 1m"
              f" | summarize n = count(), worst = max(gap), big = make_list_if(strcat(format_datetime(prev_t + {J}, 'MM-dd HH:mm'), ' から ', tostring(round(gap, 1)), '分'), gap > 2)"
              .replace("| extend gap", "| extend prev_t = prev(at_utc) | extend gap"))[0]
        e = q(f"{t} | where {since} and log_kind == 'error' | summarize count(), take_any(substring(detail, strlen(detail) - 200))")[0]
        print(f"  {name}: {r[0]}回、最長の途切れ {r[1]:.1f}分、途切れ {list(r[2]) or 'なし'}、失敗 {e[0]}回" + (f"　例: {e[1]}" if e[0] else ""))
    print("\n15分ごとの電気の記録（家の時計が進んでいるか）")
    r = q(f"events | where {w} and event_type == 'meter' | summarize take_any(occurred_at) by event_id | summarize n = dcount(occurred_at), lo = min(occurred_at), hi = max(occurred_at)")[0]
    want = (r[2] - r[1]) // 15 + 1
    print(f"  {r[0]}／{want}回そろっている（{r[1] // 1440 + 1}日目 {r[1] % 1440 // 60}:{r[1] % 60:02d} ～ {r[2] // 1440 + 1}日目 {r[2] % 1440 // 60}:{r[2] % 60:02d}）")
    print("\n0時の切り替わり")
    for d, lo, hi, kwh in q(f"events | where {w} and event_type == 'meter' | extend d = occurred_at / 1440 | summarize arg_min(occurred_at, f = todouble(payload.solar_kwh), y0 = todouble(payload.elec_yen)),"
                            " arg_max(occurred_at, l = todouble(payload.solar_kwh), y1 = todouble(payload.elec_yen)) by d | order by d asc | project d, y0, y1, l"):
        print(f"  {d + 1}日目: 電気代 はじめ {lo:.1f}円 → 最後 {hi:.1f}円、発電 {kwh:.1f}kWh")
    print("\n予報（どこから入れたか）")
    for (x,) in q(f"home_log | where {since} and log_kind == 'weather' | order by at_utc asc | project strcat(format_datetime(at_utc + {J}, 'MM-dd HH:mm:ss'), '　', detail)"):
        print("  " + x)
    print("\n勧め")
    for x in q(f"recommendations_live | where {w} | summarize count(), countif(changed) by scene"):
        print(f"  {x[0]}: {x[1]}件（段取りを変えたもの {x[2]}件）")
    print("  答えのなかった場面:", q(f"SceneTriggers('{run}') | where scene != 'rain' | join kind=leftanti (recommendations_live | where {w} | distinct t) on t | count")[0][0], "件（見張り役が場面としなかったものもふくむ）")
    print("\n見込みと結果の行:", q(f"LedgerRows() | where {w} | count")[0][0], "件")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main(sys.argv[1] if len(sys.argv) > 1 else None)

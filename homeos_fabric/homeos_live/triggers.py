"""場面のきっかけの見張り役（KQL の SceneTriggers と同じ規則を Python で）。

KQL（kql/setup.kql の SceneTriggers）は、イベントと家の状態の要約（house_state の payload.summary）だけで
「場面になりそうな5分」を拾う。計算の重いもの（明日の発電の見積もり）と、同じ日に2回出さない判定は
ノートブックの scenes.Watcher がする。KQL の候補は Watcher が場面にするものを必ず含む（テストで確かめる）。

  daily      5時の予報                                  → 今日の段取り（蓄電池）
  rain       予報で、今〜17時に雨の確率0.5以上の時間がある、かつ洗濯物が外（か外に干す予定）
  forecast_change  5時の今日の予報・17時の明日の予報で、「雨」と「雨なし」が入れ替わった（会議の方針がある家だけ、Watcher が場面にする）
  fever      学校からの電話・2日目の朝の「まだ熱がある」
  late       パパの「遅くなる」。夕食の予定は見ない（会議の方針がある家は、惣菜や簡単な料理の日でも場面になる。方針のない家で手作りの日だけに絞るのは Watcher）
  late_mama  ママの「遅くなる」。同上
  food_spoil 冷蔵庫の食材が傷みかけている
  food_sale  特売で買った
  battery    明日の予報が出て、蓄電池が6割未満
  drink      （独身）急な飲み会・残業で夕食がいらない連絡
  guests     （老夫婦）子や孫が夕食に来る連絡で、夕食がまだ・手作りの日
"""
from __future__ import annotations

OBS_TYPES = ("forecast", "forecast_tomorrow", "late_notice", "late_notice_mama", "school_call",
             "fever_continues", "food_spoiling", "sale_bought", "drink_notice", "guests_notice")


def _hits(e: dict, s: dict) -> list[str]:
    t, p = e["event_type"], e["payload"]
    m = int(e["occurred_at"]) % 1440
    out = []
    if t in ("forecast", "forecast_tomorrow") and p.get("changed"):
        out.append("forecast_change")
    if t == "forecast":
        if p.get("issued_at") == 300:
            out.append("daily")
        laundry_ok = s["laundry"] == "out" or (s["laundry"] in ("none", "wash") and s["method"] == "outdoor")
        if laundry_ok and any(p["rain_p"][h] >= 0.5 for h in range(m // 60, 17)):
            out.append("rain")
    elif t in ("school_call", "fever_continues"):
        out.append("fever")
    elif t == "late_notice":
        out.append("late")
    elif t == "late_notice_mama":
        out.append("late_mama")
    elif t == "food_spoiling":
        out.append("food_spoil")
    elif t == "sale_bought":
        out.append("food_sale")
    elif t == "drink_notice":
        out.append("drink")
    elif t == "guests_notice":
        if s["dinner"] == "handmade" and not s["dinner_done"]:
            out.append("guests")
    elif t == "forecast_tomorrow":
        if s["soc"] < 0.6 * s["cap"]:
            out.append("battery")
    return out


def local_triggers(events: list[dict]) -> list[dict]:
    """KQL の SceneTriggers(run) と同じ行（t・event_id・scene）を返す。"""
    states = {int(e["occurred_at"]): e["payload"]["summary"] for e in events if e["event_type"] == "house_state"}
    rows = []
    for e in events:
        if e["event_type"] not in OBS_TYPES:
            continue
        t = int(e["occurred_at"])
        if t not in states:
            continue
        for sc in _hits(e, states[t]):
            rows.append({"t": t, "event_id": e["event_id"], "scene": sc})
    return sorted(rows, key=lambda r: (r["t"], r["event_id"]))

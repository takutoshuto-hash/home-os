"""家族会議で決めた方針を、家が受け取るところ。形は 方針の受け口_2026-12-15.md。

家は、受け取った方針を確かめ（check）、小さくして h.family_policy に持つ（compact）。家の写しに入るので、司令塔は写しだけを読めばよい。
名前と既定の値は、担当2の homeos/plan_1216.json に合わせる。値は結果を見る前に決めた。ただし、簡単な料理の日数（easy_dinners）と「今のまま」の線の直し（others_ok）は除く。この2つは、開発用の結果を見たあとに決めた。
"""
from __future__ import annotations

import datetime as dt
from dataclasses import replace

from homeos.engine import recommend
from homeos.lifestyles import CHOICES, JA, USUAL, apply_style
from homeos.propose import KINDS, action_of, recommend_by_policy

PRIORITY = {"family_time": "家族の時間", "enjoy_food": "食を楽しむ", "save_money": "お金をためる", "easy_evening": "ゆとり"}       # homeos/plan_1216.json の policies
KEEP = {"dinner_by": "夕食を作り始める時刻", "stop_at": "家事をやめる時刻", "late_days": "家事が22時を過ぎてよい日（週）", "food_week": "食費（月〜土）", "easy_dinners": "簡単な料理と惣菜の夕食（平日、週）"}
NO_LIMIT = ("easy_dinners",)               # max が None なら制限なし（送る途中で null が落ちて項目がなくても同じ）。送らなかった条件は、plan_1216.json の既定の値になる


def check(p: dict, today: dt.date) -> str | None:
    """受け取れない理由。受け取れるなら None。"""
    try:
        start = dt.date.fromisoformat(str(p["from_date"])[:10])            # Eventhouse は日付らしい文字を日時に変えて返す
        pr = p["priority"]
        if not isinstance(pr, dict) or pr.get("what") not in PRIORITY:
            return "今週いちばん大事にすることは、4つの中から1つだけ選んでください"
        bad = [x.get("what") for x in p.get("keep") or [] if x.get("what") not in KEEP or not (isinstance(x.get("max"), (int, float)) or x["what"] in NO_LIMIT and x.get("max") is None)]
        if bad:
            return f"知らない条件があります: {'・'.join(map(str, bad))}"
        extra = (p.get("allow") or {}).get("max", 0)
        if not isinstance(extra, (int, float)) or extra < 0:
            return "増えてよいお金は、0円以上で入れてください"
        for habit, value in (p.get("habits") or {}).items():
            if value not in CHOICES.get(habit, ()):
                return f"知らない習慣があります: {habit}"
    except (KeyError, TypeError, ValueError, AttributeError):
        return "方針の形が正しくありません"
    return "過ぎた日からは始められません" if start < today else None


def compact(p: dict, policy_id: str, no: int) -> dict:
    """選び方に使う分だけ。"""
    return {"no": no, "id": policy_id, "from": str(p["from_date"])[:10].replace("-", ""), "priority": p["priority"]["what"],
            "extra_yen": float((p.get("allow") or {}).get("max", 0)), "keep": {x["what"]: None if x.get("max") is None else float(x["max"]) for x in p.get("keep") or []}, "habits": dict(p.get("habits") or {})}


def habits_ja(habits: dict) -> str:
    return "、".join(f"{JA[k][0]}: {JA[k][1](v)}" for k, v in habits.items()) or "変えない"


def live_by(cfg, policy: dict | None):
    """会議で選んだ習慣を、家族の設定に入れる（今の暮らしから、選んだ習慣だけを変える）。家と司令塔の両方で、同じ設定にする。"""
    if policy is not None:
        apply_style(cfg, {**USUAL, **policy.get("habits", {})})


def of(h) -> dict | None:
    return getattr(h, "family_policy", None)


def decide(h, sc) -> dict:
    """会議の方針があり、雨・発熱・遅い帰りの場面なら、方針で選ぶ（homeos/propose.py）。ほかは今までの選び方。"""
    p = of(h)
    return recommend_by_policy(h, sc, p) if p and sc.kind in KINDS else recommend(h, sc, seed=0)


def watch(watcher, h):
    """「予報が変わった」の場面は、会議の方針がある家だけに出す。"""
    watcher.changed = of(h) is not None


def menu(sc, chosen: str, label: str = ""):
    """方針で選んだ行動（例 "shop:net+dinner:simple"）は、場面の行動の一覧にない。名前から作って、その行動と「今のまま」の一覧にする。家と司令塔の両方で使う。"""
    return replace(sc, actions=[action_of("keep"), action_of(chosen, label)]) if ":" in chosen else sc

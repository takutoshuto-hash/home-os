"""見込みと結果の記録: 勧め1件ごとに「見込み」と「実際」を1行にする。

  led = Ledger(run_id="home-1")
  led.open(h, sc, rec)                 # 勧めが出たとき。行動を家に入れる **前** の家 h を渡す（中で写しを取る）
  led.applied(sc, "three")             # 家族が選んだ行動（受けたときは省いてよい。断ったら "keep"）
  rows = led.due(h)                    # 1ステップごと、または1日1回呼ぶ。比べる日数が終わった勧めだけを1行ずつ返す

金額や分は、勧めが出た時刻から期間の終わりまでの合計（どの日も1回だけ数える）。
比べる日数は、勧めを計算したときの先読みの日数（ふつう3日、食材は6日）。列は COLS（意味は README「見込みと結果の列」）。

実際の値には2種類ある。混ぜないこと。
  actual_*    … その家で本当に起きた値。期間中に出たほかの勧めの影響も入る。分けられないので other_recs（件数）と
                 mixed を付ける。勧めを断った行も mixed=True。
                 実際の家庭でも測れるのはこれだけ。
  sim_*       … 同じ時点の家の写しを、本当の天気と予定で、この勧めだけを変えて走らせ直した値（あとの勧めはなし）。
                 sim_chosen_* は勧めた行動、sim_keep_* は「このままだったら」。**仮想の家だから出せる値**で、実際の家庭では測れない。
"""
from __future__ import annotations

from .house import score_of
from .misses import hindsight
from .year import run

KEYS = ("elec_yen", "food_yen", "chore_min", "shopping_min", "loss_g", "pref_yen", "score")
COLS = (["run_id", "seq", "household", "day", "date", "minute", "end_day", "horizon_days", "scene", "chosen", "applied", "changed",
         "expected_gain", "win_rate", "expected_score_low", "expected_score_high"]
        + [f"expected_{k}" for k in KEYS] + [f"expected_keep_{k}" for k in KEYS] + [f"actual_{k}" for k in KEYS]
        + ["other_recs", "mixed"] + [f"sim_chosen_{k}" for k in KEYS] + [f"sim_keep_{k}" for k in KEYS]
        + ["sim_gain", "sim_in_range", "sim_hit"])


class Ledger:
    def __init__(self, run_id: str = "", household: str = "family"):
        self.run_id, self.household, self.seq = run_id, household, 0
        self.waiting = []
        self.history = []             # (番号, (日, 分), 入れた行動)。ほかの勧めが混ざったかを数える

    def open(self, h, sc, rec):
        """勧めが出たとき。行動を家に入れる前の家を渡す。"""
        self.waiting.append({"seq": self.seq, "snap": h.clone(h.world, dt=5, noise=False), "sc": sc, "rec": rec,
                             "applied": rec["chosen"], "met": dict(h.met), "at": (h.d, h.m),
                             "end": h.d + round(rec["horizon_days"] + h.m / 1440), "date": h.wd.date.isoformat()})
        self.history.append((self.seq, (h.d, h.m), rec["chosen"]))
        self.seq += 1

    def applied(self, sc, key: str):
        """家族が選んだ行動（勧めと違うとき、断ったときだけ呼べばよい）。"""
        e = next(e for e in reversed(self.waiting) if (e["sc"].kind, e["sc"].day, e["sc"].minute) == (sc.kind, sc.day, sc.minute))
        e["applied"] = key
        i = next(i for i, x in enumerate(self.history) if x[0] == e["seq"])
        self.history[i] = (e["seq"], self.history[i][1], key)

    def due(self, h) -> list[dict]:
        """比べる日数が終わった勧め（期間の最後の日の24時を過ぎたもの）を、1行ずつ返す。返したものは待ちから消える。"""
        ready = [e for e in self.waiting if h.d >= e["end"]]
        out = [self._row(h, e) for e in ready]
        self.waiting = [e for e in self.waiting if h.d < e["end"]]
        return out

    def _row(self, h, e):
        rec, (d, m) = e["rec"], e["at"]
        opt = {o["key"]: o["period"] for o in rec["options"]}
        base = rec["options"][0]["key"]
        ch, kp = opt[rec["chosen"]], opt[base]
        rows = [r for r in h.day_rows if d <= r["day"] < e["end"]]
        if len(rows) != e["end"] - d:
            raise ValueError("期間の日の記録（day_rows）が足りない。写しから戻した家ではなく、動き続けている家を渡す")
        act = {k: sum(r[k] for r in rows) - v for k, v in e["met"].items() if isinstance(v, (int, float))}
        act["loss_g"] = act["loss_direct_g"] + act["loss_leftover_g"]
        act["score"] = score_of(h.cfg, act)
        sim = hindsight(e["snap"], e["sc"], rec)
        sc_, sk = sim[rec["chosen"]], sim[base]
        # この勧めのあと、期間の終わりまでに入った「このまま」以外の行動（前の勧めは、写しの時点でもう家に入っている）
        others = [k for s, at, k in self.history if s > e["seq"] and at < (e["end"], 0) and k != "keep"]
        mine = e["applied"] == rec["chosen"]
        r = {"run_id": self.run_id, "seq": e["seq"], "household": self.household, "day": d, "date": e["date"], "minute": m,
             "end_day": e["end"], "horizon_days": rec["horizon_days"], "scene": rec["scene"], "chosen": rec["chosen"], "applied": e["applied"],
             "changed": rec["changed"], "expected_gain": round(kp["score"] - ch["score"], 1), "win_rate": rec["win_rate"],
             "expected_score_low": ch["score_low"], "expected_score_high": ch["score_high"],
             "other_recs": len(others), "mixed": bool(others) or not mine,
             "sim_gain": round(sk["score"] - sc_["score"], 1),
             "sim_in_range": ch["score_low"] <= sc_["score"] <= ch["score_high"],
             "sim_hit": (sc_["score"] <= sk["score"]) if rec["changed"] else None}
        for k in KEYS:
            r[f"expected_{k}"], r[f"expected_keep_{k}"] = ch[k], kp[k]
            r[f"actual_{k}"], r[f"sim_chosen_{k}"], r[f"sim_keep_{k}"] = round(act[k], 1), round(sc_[k], 1), round(sk[k], 1)
        return {c: r[c] for c in COLS}


def run_with_ledger(cfg, world, ndays=365, accept=None, run_id="", household="family"):
    """1年を回しながら記録する（まとめて確かめる用）。→ (家, 場面の記録, 行)"""
    led, rows = Ledger(run_id, household), []

    def on_rec(h, sc, rec):
        rows.extend(led.due(h))
        led.open(h, sc, rec)
        if last and not last[0]:
            led.applied(sc, sc.actions[0].key)
    last = []

    def acc(h, sc, rec):
        last[:] = [bool(accept(h, sc, rec))]
        return last[0]
    h, log = run(cfg, world, "homeos", ndays, on_rec=on_rec, accept=acc if accept else None)
    return h, log, rows + led.due(h)

"""司令塔（Fabric のノートブックで動く部分。手元でも同じものを動かせる）。

置き場（store）から1つの実行（run）の「場面のきっかけの候補」（KQL の SceneTriggers）を読み、
その5分のイベントと家の状態の写し（house_state）がそろったら:
  1. 写しから家を作り直す（snapshot.restore）。本当のことは入っていない
  2. 場面の見張り役（scenes.Watcher）で場面を決める（同じ日に2回は出さない、明日の発電の見積もり など）
  3. エンジン（engine.recommend）で「このままだと／こうすると」を比べ、家族への一言を作る
  4. recommendations_live に1行書く（家はこれを読んで動く）

store に要るもの:
  store.run_info(run)            -> run_start の payload（家族の種類・電気代の理想の元など）。まだなければ None
  store.triggers(run, after_t)   -> SceneTriggers の行 [{t, event_id, scene}]（t > after_t）
  store.step_events(run, t)      -> その5分のイベント全部
  store.ended(run)               -> 家が run_end を送ったか
  store.write(row)               -> 勧めを1行書く
"""
from __future__ import annotations

import time
from datetime import datetime, timezone

from homeos.config import load_household
from homeos.real_weather import load_real

from . import family_policy, snapshot
from .home import make_watcher
from .triggers import OBS_TYPES


def five_of(sc, act, rec: dict) -> dict:
    """画面に出す5つ: 何が変わった・何をする・なぜ・お金と時間と予定・望む暮らし。差はどれも「今のまま」と比べた未来の平均。
    エンジンが計算していないものは None のまま（言葉で埋めない）。方針で選ぶエンジン（担当2）が返す名前があれば、そちらを使う。"""
    d = next(o for o in rec["options"] if o["key"] == rec["chosen"]).get("delta") or {}
    add = lambda *ks: round(sum(d.get(k) or 0 for k in ks), 1)                      # noqa: E731
    return {"what": rec.get("what_changed", sc.title), "do": rec.get("do", act.label if rec["changed"] else "今のままで大丈夫"), "why": rec.get("why"),
            "effect": {"yen": rec.get("d_yen", add("elec_yen", "food_yen")), "time_min": rec.get("d_time_min", add("chore_min", "shopping_min")), "plan": rec.get("d_schedule"), "days": rec.get("horizon_days")},
            "life": rec.get("ideal_link"), "same_for_all": rec.get("same_for_all")}


def to_obs(e: dict, day0: int) -> dict:
    t = int(e["occurred_at"])
    return {"type": e["event_type"], "day": day0 + t // 1440, "minute": t % 1440, **e["payload"]}


class LiveController:
    def __init__(self, run_id: str, written: list[dict] | None = None):
        """written: この実行でもう書いた勧め（途中から動かし直すとき）。はじめから読み直し、書いた分は計算も書き込みもしない。"""
        self.run_id = run_id
        self.cfg = None
        self.day0 = None
        self.watcher = None
        self.done_t = -1
        self.known = {(r["scene"], int(r["day"]), int(r["minute"])): r["chosen"] for r in written or []}
        self.n_written = max((int(r["seq"]) for r in written or []), default=-1) + 1
        self.finished = False
        self.d = None                # D（家全体＋選び直す）の実行なら (rule, a, b, price)

    def _setup(self, store) -> bool:
        info = store.run_info(self.run_id)
        if info is None:
            return False
        # 家族の設定は family.json／single.json／elderly.json。本物の天気の家は、ふだんの発電だけ実データの値
        self.cfg = (load_real if info.get("weather") == "real" else load_household)(info.get("household", "family"))
        self.household = info.get("household", "family")
        if info.get("d"):                     # D の家: six_homes と同じ設定（決めた習慣 C）と、同じ見張り役
            from . import d_choice
            x = info["d"]
            self.cfg, _, rule, a, b = d_choice.setup(str(x["cal"]), int(x["seed"]), int(x["price"]))
            self.d = (rule, a, b, int(x["price"]))
            self.day0 = int(info["day0"])
            self.watcher = d_choice.watcher(self.cfg)
            return True
        self.cfg["ideal"]["elec_month_yen_baseline"] = info.get("elec_month_yen_baseline")
        self.day0 = int(info["day0"])
        self.watcher = make_watcher(self.cfg)
        return True

    def poll(self, store) -> list[dict]:
        if self.cfg is None and not self._setup(store):
            return []
        out = []
        rows = store.triggers(self.run_id, self.done_t)
        ts = sorted({int(r["t"]) for r in rows})
        for t in ts:
            evs = store.step_events(self.run_id, t)
            st = next((e for e in evs if e["event_type"] == "house_state"), None)
            n_house = sum(1 for e in evs if e["event_type"] not in ("house_state", "meter"))
            if st is None or n_house < int(st["payload"]["n_events"]):
                break                         # この5分のイベントがまだそろっていない。次の確認で
            evs = sorted(evs, key=lambda e: e["event_id"])
            trig = {r["event_id"] for r in rows if int(r["t"]) == t}
            out.extend(self._decide_step(t, evs, st, trig, store))
            self.done_t = t
        else:
            if store.ended(self.run_id) and not store.triggers(self.run_id, self.done_t):
                self.finished = True
        return out

    def _decide_step(self, t, evs, st, trig, store) -> list[dict]:
        if self.d:
            return self._decide_d(t, evs, st, trig, store)
        h = snapshot.restore(st["payload"]["state"], self.cfg)
        family_policy.live_by(self.cfg, family_policy.of(h))                  # 会議で選んだ習慣（写しに入っている）
        family_policy.watch(self.watcher, h)
        obs_evs = [e for e in evs if e["event_type"] in OBS_TYPES]
        scenes = self.watcher.detect(h, [to_obs(e, self.day0) for e in obs_evs])
        rows = []
        for sc in scenes:
            if (sc.kind, sc.day, sc.minute) in self.known:                # もう書いた勧め
                chosen = self.known[(sc.kind, sc.day, sc.minute)]
                next(a for a in family_policy.menu(sc, chosen).actions if a.key == chosen).apply(h)
                h._presence()
                continue
            t0 = time.perf_counter()
            rec = family_policy.decide(h, sc)
            label = next(o["label"] for o in rec["options"] if o["key"] == rec["chosen"])
            act = next(a for a in family_policy.menu(sc, rec["chosen"], label).actions if a.key == rec["chosen"])
            act.apply(h)                       # 同じ5分に場面が2つあれば、1つめの行動を入れた家で2つめを比べる
            h._presence()
            te = next((e for e in obs_evs if e["event_id"] in trig), obs_evs[0] if obs_evs else st)
            row = {
                "run_id": self.run_id, "seq": self.n_written, "t": t, "day": sc.day, "minute": sc.minute,
                "scene": sc.kind, "no": sc.no, "title": sc.title,
                "trigger_event_id": te["event_id"], "trigger_sent_utc": te.get("ingested_at"),
                "chosen": rec["chosen"], "chosen_label": act.label, "changed": rec["changed"],
                "gain_yen": rec["gain_yen"], "win_rate": rec["win_rate"], "message": rec["message"],
                "options": rec["options"],               # エンジンが返した列を全部残す（比べる列が増えてもここは直さない）
                # five と policy は context に入れる（表の列を増やさないので、動いている司令塔を止めずに足せる）
                "context": {**rec["context"], "five": five_of(sc, act, rec), "policy": family_policy.of(h),
                            **{k: rec[k] for k in ("reason", "confirmed", "ask", "by_policy", "left_yen") if k in rec}}, "horizon_days": rec["horizon_days"], "futures": rec["futures"],
                "compute_ms": round((time.perf_counter() - t0) * 1000),
                "decided_utc": datetime.now(timezone.utc).isoformat(),
            }
            if sc.kind == "rain" and te["payload"].get("observed"):       # 予報ではなく、アメダスで降り出しを見た
                row["title"] = "予報になかった雨が降り出した"
                if "five" not in rec:                  # 方針で選んだときは、エンジンがもうそう書いている
                    row["message"] = row["message"].replace(sc.title, row["title"], 1)
                    row["context"]["five"]["what"] = row["title"]
            self.n_written += 1
            store.write(row)
            rows.append(row)
        return rows


    def _decide_d(self, t, evs, st, trig, store) -> list[dict]:
        """D: 写しから戻した家で、six_homes.plan_family をそのまま呼ぶ。場面は propose.KINDS で数える期間の中だけ。"""
        from . import d_choice
        rule, a, b, price = self.d
        h = snapshot.restore(st["payload"]["state"], self.cfg)
        obs_evs = [e for e in evs if e["event_type"] in OBS_TYPES]
        rows = []
        for sc in self.watcher.detect(h, [to_obs(e, self.day0) for e in obs_evs]):
            if not d_choice.in_scope(h, sc, a, b):
                continue
            if (sc.kind, sc.day, sc.minute) in self.known:
                d_choice.apply(h, self.known[(sc.kind, sc.day, sc.minute)])
                continue
            t0 = time.perf_counter()
            r = d_choice.decide(h, sc, rule)
            d_choice.apply(h, r["chosen"])
            te = next((e for e in obs_evs if e["event_id"] in trig), obs_evs[0] if obs_evs else st)
            row = {"run_id": self.run_id, "seq": self.n_written, "t": t, "day": sc.day, "minute": sc.minute,
                   "scene": sc.kind, "no": sc.no, "title": sc.title, "trigger_event_id": te["event_id"], "trigger_sent_utc": te.get("ingested_at"),
                   "chosen": r["chosen"], "chosen_label": r["label"], "changed": r["chosen"] != "keep",
                   "gain_yen": None if r["d_yen"] is None else -r["d_yen"], "win_rate": None, "message": d_choice.message(sc, r, price),
                   "options": [r], "context": {"d": {"price": price, "rule": list(rule), "next": bool(sc.context.get("next"))}},
                   "horizon_days": None, "futures": None,
                   "compute_ms": round((time.perf_counter() - t0) * 1000), "decided_utc": datetime.now(timezone.utc).isoformat()}
            self.n_written += 1
            store.write(row)
            rows.append(row)
        return rows


# ---------------------------------------------------------------- 手元の置き場（遅れゼロ）
class LocalStore:
    """Eventstream と Eventhouse の代わり。同じ司令塔を手元の1つのプロセスで動かす。"""

    def __init__(self):
        self.ev: dict[str, list] = {}
        self.recs: list[dict] = []

    def add(self, run_id, evs):
        self.ev.setdefault(run_id, []).extend(evs)

    def run_info(self, run_id):
        return next((e["payload"] for e in self.ev.get(run_id, []) if e["event_type"] == "run_start"), None)

    def triggers(self, run_id, after_t=-1):
        from .triggers import local_triggers
        return [r for r in local_triggers(self.ev.get(run_id, [])) if r["t"] > after_t]

    def step_events(self, run_id, t):
        return [e for e in self.ev.get(run_id, []) if e["occurred_at"] == t]

    def ended(self, run_id):
        return any(e["event_type"] == "run_end" for e in self.ev.get(run_id, []))

    def write(self, row):
        self.recs.append(row)

    def release(self):
        """遅れて届く分を届ける（遅れのまねをする置き場用。ここでは何もしない）。"""

    def recs_for(self, run_id, from_seq=0):
        return [r for r in self.recs if r["run_id"] == run_id and r["seq"] >= from_seq]

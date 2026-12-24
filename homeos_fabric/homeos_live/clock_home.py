"""本物の時計と東京の天気で動く仮想の家。Fabric のノートブック nb_homeos_home の中で動く（PC はいらない）。

家は今の時刻まで5分ずつ進み、変化を Eventstream に送り、recommendations_live に届いた勧めを家に入れる。
天気は、過去の気象庁の観測を今の時計に合わせて流す homeos.replay（既定）か、気象庁の今の発表を読む homeos.live_weather。どちらも、まだ起きていない時間は空のまま。急な出来事は、人がボタンを押したときだけ起きる。

止まっても続きから始められるようにする決まり
  - 家・天気・答え合わせの待ち・まだ送っていないイベントを、1つのかたまりで保存してから送る。
  - 動かし直したら、残っていたイベントを同じ番号でもう一度送る（読む側は番号で重なりを除く）。
  - 止まっていた間の時間は、早送りで追いつく。30分より遅れて届いた勧めは家に入れない（「このまま」として記録する）。
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import json
import time
import traceback
import urllib.parse
from pathlib import Path

import requests

from homeos.house import House
from homeos.ledger import Ledger
from homeos.live_weather import LiveWeather, now
from homeos.real_weather import load_real
from homeos.replay import ReplayWeather
from homeos.world import DAY_AHEAD

from . import family_policy, snapshot
from .fabric_loop import KustoRest, _dyn, _lit
from .home import LiveHome, household_of, now_utc
from .turn import KustoBoard, Lost, Turn

LATE_MIN = 30                  # 家の時計でこれより遅れて届いた勧めは、もう入れない
WHY = {"late": "もう帰っているか、今日は仕事の日ではありません", "late_mama": "もう帰っているか、今日は仕事の日ではありません",
       "fever": "休みの日か、もう下校の時刻です"}
# ボタン → 家の「済んだ」の印と、すぐ出す連絡。ここにないボタン（画面にないもの）は、押されても断る
NOTICE = {"late": ("late", "late_notice", {"who": "husband", "eats_out": True}),
          "late_mama": ("late_mama", "late_notice_mama", {"who": "wife"})}


def with_source(events: list[dict], world) -> list[dict]:
    """予報のイベントに、出どころを付ける。気象庁の今の発表のときは発表そのもの（文・確率・時刻）で、画面に出すのはこちらだけ。
    過去の観測を流すときは「仮想の予報」の印（virtual）。予報にない雨を家で見たときは observed。"""
    for e in events:
        if e["event_type"] not in ("forecast", "forecast_tomorrow"):
            continue
        fc = world.day(e["day"]).fc[e["payload"]["issued_at"]] if e["event_type"] == "forecast" else world.day(e["day"] + 1).fc[DAY_AHEAD]
        e["payload"] = {**e["payload"], "observed": bool(fc.get("observed")), **({"jma": fc["jma"]} if "jma" in fc else {"virtual": True})}
        if "jma" in fc or fc.get("observed"):
            e["payload"].pop("nowcast", None)              # 気象庁の発表と、家で見た雨だけなので、「雨雲が近い」とは言わない
    return events


class ClockHome(LiveHome):
    def __init__(self, cfg, lw: LiveWeather, run_id: str, ndays: int, seed: int = 1):
        super().__init__(cfg, lw.world, seed, lw.d0, ndays, run_id)
        self.lw = lw
        self.ledger = Ledger(run_id, household_of(cfg))
        self.snaps = {}            # 場面が出たときの家の写し（行動を入れる前）
        self.outbox = []           # まだ送っていないイベント
        self.rows_out = []         # まだ書いていない答え合わせ
        self.next_rec = 0          # 次に読む勧めの番号
        self.pressed = set()       # 済んだボタン
        self.last_press_t = -1
        self.spent = []            # 提案で増減したお金 [(日, 円)]。「今のまま」と比べた見込み
        self.policies = []         # 受け取った方針 [(使い始める日, 中身)]
        self.n_saved = 0

    def warm_up(self):
        House.track, was = True, House.track               # 夕方からの時間（子どもと過ごした分・家事の終わり）も数える。結果の数字は変わらない
        try:
            e = super().warm_up()
        finally:
            House.track = was
        self.h.track = True
        src = getattr(self.lw, "weather_from", None)        # 過去の観測を流すときの、はじめの日の観測の日付
        e["payload"].update(weather="real", start_date=self.lw.today.date.isoformat(), weather_from=src and src.isoformat())
        self.outbox.append(e)
        self.outbox += [self.day_result(r, True) for r in self.h.day_rows[-7:]]       # 会議の「先週」。早送りで暮らした分
        return e

    def day_result(self, r: dict, warm: bool = False) -> dict:
        """1日の実績（振り返り用）。warm は、ライブの前の早送りで暮らした日。"""
        e = r.get("eve") or {}
        wd = self.h.world.day(r["day"])
        return self.event("day_result", {
            "date": wd.date.isoformat(), "weekday": wd.weekday, "workday": bool(wd.workday), "warm": warm, "policy_no": (family_policy.of(self.h) or {}).get("no"),
            **{k: round(r[k], 1) for k in ("elec_yen", "food_yen", "chore_min", "shopping_min", "solar_kwh")},
            "loss_g": round(r["loss_direct_g"] + r["loss_leftover_g"] + r["loss_plate_g"], 1), "dinner": r["dinner"], "wet": int(r["wet"]),
            "kid_min": e.get("kid_min"), "chores_end": e.get("end"), "dinner_at": e.get("dinner_at")}, -2)

    def clock(self) -> dt.datetime:
        return dt.datetime.combine(self.lw.start, dt.time()) + dt.timedelta(days=self.h.d, minutes=self.h.m)

    def step(self):
        return with_source(super().step(), self.world)

    def after_step(self):
        self.lw._see(self.clock(), self.at)

    def found(self, sc):
        super().found(sc)
        self.snaps[(sc.kind, sc.day, sc.minute)] = self.h.clone(self.h.world, dt=self.h.dt, noise=False)

    def tick(self, at: dt.datetime) -> bool:
        """次の5分がもう過ぎていれば、1つ進める。"""
        if self.finished or self.clock() + dt.timedelta(minutes=self.h.dt) > at:
            return False
        self.at = at
        if self.h.m == 0:
            self.use_policy()
            self.h.week_state = self.week_state()
        self.outbox += self.step()
        self.outbox += self.observations()
        if self.h.m == 0:
            self.rows_out += self.ledger.due(self.h)
            self.outbox.append(self.day_result(self.h.day_rows[-1]))
        if self.finished:
            self.outbox.append(self.event("run_end", {}, self.t_of(self.h.d, self.h.m)))
        return True

    def observations(self) -> list[dict]:
        """今日の、まだ送っていないアメダスの10分値（生の値）。場面のきっかけにはしない（occurred_at はボタンと同じ −2）。あとから直った値は、もう一度送る。"""
        sent, today, out = self.__dict__.setdefault("obs_sent", {}), self.clock().date(), []
        for t, v in sorted(self.lw.seen_at.items()):
            if (t - dt.timedelta(minutes=1)).date() == today and sent.get(t) != v:
                sent[t] = v
                out.append(self.event("observation", {"station": "44132", "rain_station": getattr(self.lw.src, "filled", {}).get(t, "東京"), "observed_at": t.isoformat() + "+09:00", "rain_mm_10m": v[0], "sun_min_10m": v[1],
                                                      "seen_at": self.at.isoformat(timespec="seconds") + "+09:00"}, -2))
        for t in [t for t in sent if t.date() < today]:
            del sent[t]
        return out

    # ------------------------------------------------------------ 勧め
    def take(self, rec: dict) -> str:
        """Fabric から届いた勧めを、答え合わせに載せてから家に入れる。"""
        key = (rec["scene"], int(rec["day"]), int(rec["minute"]))
        self.next_rec = int(rec["seq"]) + 1
        snap = self.snaps.pop(key, None)
        if snap is None:
            return "家に場面がない"
        sc = family_policy.menu(self.menus[key], rec["chosen"])
        self.ledger.seq = int(rec["seq"])                        # 番号を recommendations_live とそろえる
        self.ledger.open(snap, sc, rec)
        if (self.h.d - sc.day) * 1440 + self.h.m - sc.minute > LATE_MIN:
            self.ledger.applied(sc, sc.actions[0].key)
            self.pending = [k for k in self.pending if k != key]
            return "遅れて届いたので入れない"
        self.apply(rec)
        if ":" in rec["chosen"]:                                  # 方針で選んで変えた提案だけ（ほかの場面の差は、残る食材の分を引いていないので混ぜない）
            self.spent.append((sc.day, float((((rec.get("context") or {}).get("five") or {}).get("effect") or {}).get("yen") or 0)))
            self.h.week_state = self.week_state()
        return "入れた"

    # ------------------------------------------------------------ 家族会議の方針
    def use_policy(self):
        """使い始める日が来た方針のうち、いちばん新しいものにする。"""
        for day, p in self.policies:
            if day <= self.h.d:
                self.h.family_policy = p
        family_policy.live_by(self.cfg, family_policy.of(self.h))
        family_policy.watch(self.watcher, self.h)

    def week_state(self) -> dict:
        """今週（月曜から）、方針で選んで変えた提案の、お金の増減の見込みの合計。方針の「増えてよいお金」から引く（家の写しに入る）。食費と遅い日は、家が week_used に数えている。"""
        first = self.h.d - self.h.world.day(self.h.d).weekday
        return {"spent": round(sum(y for d, y in self.spent if d >= first), 1)}

    def receive_policy(self, p: dict, policy_id: str, received: str):
        """方針を確かめて受け取る。断ったら、前の方針のまま。今日からの方針は、次の変化から使う。"""
        self.pressed.add(policy_id)
        today, res = self.clock().date(), {"policy_id": policy_id, "received_utc": received}
        why = family_policy.check(p, today)
        if why is None:
            no = len(self.policies) + 1
            day = self.h.d + (dt.date.fromisoformat(str(p["from_date"])[:10]) - today).days
            self.policies.append((day, family_policy.compact(p, policy_id, no)))
            self.use_policy()
            res.update(policy_no=no, applied_t=max(self.t_of(self.h.d, self.h.m), self.t_of(day, 0)))
        self.outbox.append(self.event("policy_result", {**res, "ok": why is None, "why": why}, -2))

    # ------------------------------------------------------------ ボタン
    def press(self, button: str, press_id: str, received: str) -> bool:
        """ボタンの変化を、5分の区切りを待たずに入れる。5分に4回まで（超えた分は False。次の5分で）。"""
        h, wd = self.h, self.h.wd
        base = self.t_of(h.d, h.m) - h.dt
        t = max(base, self.last_press_t) + 1                    # 直前の区切りの1分後から順に使う。押した時刻は button_log
        if t >= base + h.dt or h.m == 0:
            return False
        self.pressed.add(press_id)
        why, ev = None, None
        if button == "sale":
            f, cat, g, disc = h.cfg.food, "veg", 900, 0.3
            ppg = f.yen_per_g[cat] * (1 - disc)
            lot = h._add_lot(cat, g, ppg, h.d + f.shelf_days[cat] - 1)
            h._food("grocery_yen", g * ppg)
            ev = ("sale_bought", {"lot": lot.id, "cat": cat, "g": g, "discount": disc})
        elif button not in ("late", "late_mama", "fever"):
            why = "このボタンは使えません"
        elif ((button == "late" and wd.late_notice is not None) or (button == "late_mama" and wd.wife_late_notice is not None)
              or (button == "fever" and wd.fever)):
            why = "今日はもう同じ連絡が来ています"
        else:
            try:
                self.lw.press(h, button)
            except ValueError:
                why = WHY.get(button, "今は押せません")
            else:
                if button == "fever":
                    h.done.add("call")                              # 次の5分でもう一度出ないように
                    ev = ("school_call", {"child": wd.fever["child"], "carer": wd.fever["carer"]})
                else:
                    mark, kind, payload = NOTICE[button]
                    h.done.add(mark)
                    ev = (kind, payload)
        eid = None
        if ev:
            h._presence()
            self.last_press_t = t
            e = self.event(ev[0], ev[1], t, {"day": h.d})
            eid = e["event_id"]
            scenes = self.watcher.detect(h, [{"type": ev[0], "day": h.d, "minute": t % 1440, **ev[1]}])
            for sc in scenes:
                self.found(sc)
            self.outbox += [e, self.event("house_state", {"summary": snapshot.summary(h), "n_events": 1, "n_obs": 1,
                                                          "state": snapshot.house_state(h)}, t)]
            why = None if scenes else "今夜の段取りは変わりません（比べるほどの行動がありません）"
        self.outbox.append(self.event("button_result", {"press_id": press_id, "ok": why is None, "why": why, "received_utc": received,
                                                        "trigger_event_id": eid}, -2))
        return True


# ---------------------------------------------------------------- 外とのやりとり
class EventstreamOut:
    """Eventstream のカスタムエンドポイントへ HTTPS で送る。鍵は始めるときに Fabric から受け取り、メモリーの中だけで使う。"""

    def __init__(self, connection_fn):
        self.connection_fn, self.at = connection_fn, 0.0

    def _auth(self):
        if time.time() - self.at > 1800:
            c = self.connection_fn()
            parts = dict(p.split("=", 1) for p in c["accessKeys"]["primaryConnectionString"].split(";") if "=" in p)
            self.url = f"https://{c['fullyQualifiedNamespace']}/{c['eventHubName']}"
            uri, exp = urllib.parse.quote_plus(self.url), int(time.time()) + 7200
            sig = base64.b64encode(hmac.new(parts["SharedAccessKey"].encode(), f"{uri}\n{exp}".encode(), hashlib.sha256).digest())
            self.token = (f"SharedAccessSignature sr={uri}&sig={urllib.parse.quote_plus(sig)}&se={exp}"
                          f"&skn={parts['SharedAccessKeyName']}")
            self.at = time.time()

    def send(self, events: list[dict]):
        self._auth()
        group, size = [], 0
        for e in events + [None]:
            body = json.dumps(e, ensure_ascii=False) if e else ""
            if group and (e is None or size + len(body.encode()) > 180_000):
                r = requests.post(self.url + "/messages?timeout=60", data=json.dumps([{"Body": b} for b in group]).encode(), timeout=60,
                                  headers={"Authorization": self.token, "Content-Type": "application/vnd.microsoft.servicebus.json"})
                if r.status_code != 201:
                    self.at = 0.0
                    raise RuntimeError(f"Eventstream に送れない: {r.status_code}")
                group, size = [], 0
            group.append(body)
            size += len(body.encode())


class Saver:
    """家の保存。2つのファイルに交互に書く（書いている途中で止まっても、1つ前が残る）。"""

    def __init__(self, folder, pickler):
        self.dir, self.p = Path(folder), pickler
        self.dir.mkdir(parents=True, exist_ok=True)

    def save(self, home: ClockHome):
        home.n_saved += 1
        (self.dir / f"home_{home.n_saved % 2}.pkl").write_bytes(self.p.dumps(home))

    def load(self) -> ClockHome | None:
        """いちばん新しい、読める方。ファイルがあるのに1つも読めないときは、新しい家を始めてしまわないように止まる。"""
        got = []
        for f in self.dir.glob("home_*.pkl"):
            try:
                got.append(self.p.loads(f.read_bytes()))
            except Exception as e:
                print("読めない保存:", f.name, type(e).__name__, flush=True)
        if not got and any(self.dir.glob("home_*.pkl")):
            raise RuntimeError("保存した家が1つも読めない。新しい家は始めない")
        return max(got, key=lambda h: (h.run_id.rsplit("-", 1)[-1], h.n_saved), default=None)


def new_home(household: str, seed: int, ndays: int, elec_baseline: float, at: dt.datetime, weather_from: dt.date | None) -> ClockHome:
    """weather_from: 今日の天気として流す過去の日（そこから1日ずつ進む）。None なら、気象庁の今の発表とアメダスを読む。"""
    cfg = load_real(household)
    cfg["ideal"]["elec_month_yen_baseline"] = elec_baseline
    n = ndays + 10                                                # 比べる先の日数の分だけ長くとる
    lw = ReplayWeather(cfg, at, weather_from, seed=seed, ndays=n) if weather_from else LiveWeather(cfg, at, seed=seed, ndays=n)
    pre = "" if household == "family" else household + "-"
    home = ClockHome(cfg, lw, f"home-{pre}s{seed}-d{at.timetuple().tm_yday - 1}-clock-{at:%m%d%H%M}", ndays, seed)
    home.warm_up()
    home.at = at
    lw._see(home.clock(), at)
    return home


class Runner:
    def __init__(self, k: KustoRest, out, saver: Saver):
        self.k, self.out, self.saver, self.n_note = k, out, saver, 0
        self.turn = Turn(KustoBoard(k, "home_log"), phase=0)

    def log(self, kind, detail=""):
        self.k.mgmt(f".set-or-append home_log <| print at_utc = now(), log_kind = {_lit(kind)}, detail = {_lit(str(detail)[:2000])}")

    def commit(self, home):
        """保存 → 送る。送ったあとの「空になった」は、次の保存で残る。ほかの家に引き継がれていたら、どちらもしない。"""
        self.turn.hold()
        self.saver.save(home)
        if home.outbox:
            for e in home.outbox:
                e["ingested_at"] = now_utc()
            self.out.send(home.outbox)
            home.outbox = []
        for r in home.rows_out:
            j = json.dumps(r, ensure_ascii=False, default=str).replace("'", "''")
            self.k.mgmt(f".set-or-append ledger_live <| print run_id = {_lit(r['run_id'])}, seq = tolong({r['seq']}), row = parse_json(@'{j}'), written_utc = now()")
        home.rows_out = []
        for e in home.lw.log[self.n_note:]:
            self.log("weather", f"{e['at']} {e['text']}")
        self.n_note = len(home.lw.log)

    def read_recs(self, home):
        rows = self.k.query(f"recommendations_live | where run_id == {_lit(home.run_id)} and seq >= {home.next_rec} | order by seq asc"
                            " | project seq, day, minute, scene, chosen, chosen_label, changed, win_rate, horizon_days, options, context")
        for r in rows:
            r["options"], r["context"] = _dyn(r["options"]), _dyn(r["context"])
            print(f"{now():%H:%M:%S} 勧め {r['scene']} → {r['chosen_label']}: {home.take(r)}", flush=True)
        return bool(rows)

    def buttons(self, home):
        rows = self.k.query(f"events | where run_id == {_lit(home.run_id)} and event_type in ('button_pressed', 'policy_changed') and ingestion_time() > ago(3h)"
                            " | summarize take_any(payload, event_type), at = min(ingestion_time()) by event_id | order by at asc")
        n = 0
        for r in rows:
            if r["event_type"] == "policy_changed":
                if r["event_id"] not in home.pressed:
                    home.receive_policy(_dyn(r["payload"]), r["event_id"], now_utc())
                    n += 1
            elif r["event_id"] not in home.pressed and home.press(_dyn(r["payload"])["button"], r["event_id"], now_utc()):
                print(f"{now():%H:%M:%S} ボタン {_dyn(r['payload'])['button']}", flush=True)
                n += 1
        return n > 0

    def run(self, start, max_min: float, poll_sec: float = 1.0):
        """保存された家があれば続きから。なければ start() で新しい家を作る。もう終わった家なら、何もしない（予定で何度起動されてもよいように）。"""
        if not self.turn.take():
            self.log("skip", "別の家のノートブックが動いている")
            return
        t0 = time.time()
        try:
            home = self.saver.load()
        except RuntimeError as e:
            self.log("error", e)
            self.turn.done()
            raise
        if home is not None and home.finished and not home.outbox and not home.rows_out:
            self.log("skip", f"{home.run_id} はもう終わっている")
            self.turn.done()
            return
        if home is None:
            home = start()
            self.log("start", home.run_id)
        else:
            gap = (now() - home.clock()).total_seconds() / 60
            self.n_note = len(home.lw.log)
            try:
                if not getattr(home.lw, "by_issue", False):         # 気象庁なら、過ぎた時刻の発表が分かるので要らない
                    home.lw._prev1 = home.lw.src.previous(now())[1]     # 止まっていた間の予報は「前の日に出ていた予報」で埋める
            except Exception as e:
                self.log("error", repr(e))
            self.log("resume", f"{home.run_id} 家の時計は {gap:.0f}分前、残っていたイベント {len(home.outbox)}件")
        print("実行:", home.run_id, flush=True)
        behind = True
        while time.time() - t0 < max_min * 60:
            try:
                self.turn.hold()
                if home.outbox or home.rows_out:
                    self.commit(home)                               # 前に送れなかった分
                if home.finished:
                    self.log("finished", home.run_id)
                    break
                if home.tick(now()):
                    self.commit(home)
                    w0 = time.time()
                    while home.pending and time.time() - w0 < 60:   # 勧めを待つあいだ、家の時計は進めない
                        time.sleep(poll_sec)
                        self.turn.hold()
                        if self.read_recs(home):
                            self.saver.save(home)
                    home.pending.clear()
                    continue
                if behind:
                    behind = False
                    self.log("live", f"{home.run_id} 今の時刻に追いついた（{time.time() - t0:.0f}秒）")
                if self.buttons(home):
                    self.commit(home)
                if self.read_recs(home):
                    self.saver.save(home)
            except Lost:
                self.log("yield", "別の家のノートブックに引き継がれていた")
                return
            except Exception:
                err = traceback.format_exc()
                print(err, flush=True)
                try:
                    self.log("error", err[-1500:])
                except Exception:
                    pass
                time.sleep(5)
            time.sleep(poll_sec)
        self.turn.done()

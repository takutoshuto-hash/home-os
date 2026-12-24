"""家族のボタンの画面（試作）。このPCの中だけで開く: http://127.0.0.1:8765

  python live_clock/buttons.py        # 家族会議の画面は http://127.0.0.1:8765/meeting（中身は meeting.py）
押した1行を Eventstream に送り、勧めが出たら画面に出す。5つの時刻を Eventhouse の表 button_log に残す。
"""
from __future__ import annotations

import json
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE), str(HERE.parent / "poc_small")]
import fabric_items as fi  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
import meeting  # noqa: E402
from emit import FabricOut  # noqa: E402

PORT = 8765
BUTTONS = {"late": "今日は遅くなる", "fever": "子どもが熱を出した", "sale": "特売で買いすぎた"}
PAGE = """<!doctype html><html lang="ja"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>わが家のボタン</title>
<style>body{font-family:"Segoe UI","Yu Gothic UI",sans-serif;background:#F4F7FA;color:#1F2D3A;max-width:640px;margin:32px auto;padding:0 16px}
button{display:block;width:100%;font-size:20px;padding:18px;margin:10px 0;border:1px solid #DDE3E9;border-radius:8px;background:#fff;color:#1F6FB5;cursor:pointer}
button:disabled{color:#9AA5AF}button:focus-visible{outline:3px solid #1F6FB5}#out{font-size:20px;min-height:120px;margin-top:24px}b{color:#2E8B57}table{font-size:16px;margin-top:12px}th{text-align:left;padding:4px 16px 4px 0;color:#4A5865;white-space:nowrap;vertical-align:top}</style>
<h1>わが家のボタン</h1><p id="run"></p><div id="btns"></div><div id="out" aria-live="polite"></div><p style="color:#6B7680;font-size:12px">天気は、<a href="https://www.data.jma.go.jp/risk/obsdl/index.php">気象庁ホームページ</a>の過去の観測を加工して作成。予報は、観測から作った仮想のもの</p><script>
const B=__BUTTONS__,out=document.getElementById('out');
const post=(u,b)=>fetch(u,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b)}).then(r=>r.json());
const num=(x,u,a,b)=>Math.abs(x)<.5?null:Math.abs(Math.round(x)).toLocaleString('ja-JP')+u+(x>0?a:b);
const five=f=>{const t=document.createElement('table'),e=f.effect||{},cost=[num(e.yen||0,'円','増える','減る'),num(e.time_min||0,'分','増える','減る'),e.plan].filter(Boolean).join('、');
 for(const[k,v]of[['何が変わった',f.what],['何をする',f.do],['なぜ',f.why],['今のままと比べて'+(e.days?'（'+Math.round(e.days)+'日間）':''),cost||'ほとんど変わらない'],['望む暮らし',f.life]]){if(!v)continue;
 const r=t.insertRow();const h=document.createElement('th');h.textContent=k;r.append(h);r.insertCell().textContent=v}
 const s=document.createElement('p');s.style='color:#4A5865;font-size:14px';s.textContent='お金と時間は、今の状況からの見込みです。これから起きる発熱は見込みに入っていません。実際とずれることがあります。';out.append(t,s)};
const lock=v=>document.querySelectorAll('button').forEach(b=>b.disabled=v);
for(const[k,t]of Object.entries(B)){const b=document.createElement('button');b.textContent=t;b.id=k;
 b.onclick=async()=>{lock(true);out.textContent='計算しています…';const{id}=await post('/press',{button:k});
 const p=id?await(await fetch('/wait?'+id)).json():{text:'いまは押せません（動いている家がないか、前の分を計算しています）'};out.textContent=p.text;if(p.five)five(p.five);
 if(id){const r=await post('/shown',{id}),e=document.createElement('p'),n=document.createElement('b');n.textContent='押してから '+r.sec+' 秒';e.append(n);out.append(e)}lock(false)};
 document.getElementById('btns').append(b)}
const tick=async()=>{const s=await(await fetch('/state')).json();document.getElementById('run').textContent=s.run?'動いている家: '+s.run:'動いている家がありません'};tick();setInterval(tick,5000);
</script></html>"""

from fabric_auth import CONF_PATH  # noqa: E402  （既定は poc_small/fabric_local.json。作り直したワークスペースは HOMEOS_FABRIC_CONF で）
out = FabricOut(CONF_PATH)
state = {"run": None, "press": None}


def now():
    return datetime.now(timezone.utc)


def watch():
    """動いている家を見つけ、押したボタンの勧めを待つ。"""
    while True:
        try:
            p = state["press"]
            if p and not p.get("text"):
                _, r = fi.ft.kql(f"events | where run_id == '{p['run']}' and event_type == 'button_result' and tostring(payload.press_id) == '{p['id']}'"
                                 " | project payload | take 1")
                if r:
                    p["result"] = r[0][0]
                    if not p["result"]["ok"]:
                        p["text"] = "いまは勧めがありません: " + p["result"]["why"]
                    else:
                        _, q = fi.ft.kql(f"recommendations_live | where run_id == '{p['run']}' and trigger_event_id == '{p['result']['trigger_event_id']}'"
                                         " | project message, trigger_sent_utc, written_utc, context.five | take 1")
                        if q:
                            p["sent"], p["written"], p["five"], p["text"] = q[0][1], q[0][2], q[0][3], q[0][0]      # text は最後（入った時点で画面が読む）
                if not p.get("text") and (now() - p["pressed"]).total_seconds() > 90:
                    p["text"] = "90秒待っても勧めが来ませんでした"
                time.sleep(0.3)
            else:
                _, r = fi.ft.kql("events | where EventProcessedUtcTime > ago(12m) and run_id has '-clock-' | summarize t = max(EventProcessedUtcTime),"
                                 " e = countif(event_type == 'run_end') by run_id | where e == 0 | top 1 by t | project run_id")
                state["run"] = r[0][0] if r else None
                for _ in range(20):
                    if state["press"] and not state["press"].get("text"):
                        break
                    time.sleep(0.1)
        except Exception as e:
            print("読み取りに失敗:", type(e).__name__, str(e)[:120], flush=True)
            time.sleep(2)


def save(p):
    f = lambda x: f"datetime({x.isoformat()})" if isinstance(x, datetime) else f"datetime({x})" if x else "datetime(null)"     # noqa: E731
    fi.ft.kql(".set-or-append button_log <| print press_id = '%s', run_id = '%s', button = '%s', pressed_utc = %s, received_utc = %s, sent_utc = %s,"
              " written_utc = %s, shown_utc = %s" % (p["id"], p["run"], p["button"], f(p["pressed"]), f(p.get("result", {}).get("received_utc")),
                                                     f(p.get("sent")), f(p.get("written")), f(p["shown"])))


def send(run, eid, kind, payload, t):
    out.write(json.dumps({"run_id": run, "event_id": eid, "event_type": kind, "occurred_at": -2, "payload": payload,
                          "ingested_at": t.isoformat(), "household_id": "button", "source": "button", "schema_version": 3}, ensure_ascii=False))
    out.flush()


def decide(form, t):
    """会議で決めた方針を送り、家の返事を待つ。"""
    p, why = meeting.policy(form, datetime.now().astimezone().date())
    if why:
        return why
    eid = "policy-" + uuid.uuid4().hex[:12]
    send(state["run"], eid, "policy_changed", p, t)
    while (now() - t).total_seconds() < 90:
        _, r = fi.ft.kql(f"events | where run_id == '{state['run']}' and event_type == 'policy_result' and tostring(payload.policy_id) == '{eid}' | project payload | take 1")
        if r:
            r = r[0][0]
            return f"家に伝わりました（{(now() - t).total_seconds():.1f}秒）。{p['from_date']} から使います。" if r["ok"] else "受け取れませんでした: " + r["why"]
        time.sleep(0.5)
    return "90秒待っても返事が来ませんでした。家が止まっているかもしれません（動き出したら受け取ります）"


class Page(BaseHTTPRequestHandler):
    def reply(self, body, kind="application/json"):
        b = (body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)).encode()
        self.send_response(200)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def ok(self):
        """ほかのサイトのページから勝手に押されないように、この画面からの呼び出しだけを通す。"""
        here = (f"127.0.0.1:{PORT}", f"localhost:{PORT}")
        origin = self.headers.get("Origin")
        if self.headers.get("Host") in here and (origin is None or origin.split("//")[-1] in here):
            return True
        self.send_error(403)

    def do_GET(self):
        if not self.ok():
            return
        if self.path == "/state":
            p = state["press"]
            return self.reply({"run": state["run"], "press": {"id": p["id"], "text": p.get("text")} if p else None})
        if self.path.startswith("/wait?"):
            # 勧めが来るまで返事をしない。画面のタイマーで見に行くと、裏に回ったブラウザが最大1分に1回まで間引くため
            while state["press"] and state["press"]["id"] == self.path[6:] and not state["press"].get("text"):
                time.sleep(0.05)
            return self.reply({k: (state["press"] or {}).get(k) for k in ("text", "five")})
        if self.path == "/meeting":
            return self.reply(meeting.PAGE, "text/html")
        if self.path == "/meeting/data":
            return self.reply(meeting.data(fi.ft.kql, state["run"]) if state["run"] else {"run": None})
        self.reply(PAGE.replace("__BUTTONS__", json.dumps(BUTTONS, ensure_ascii=False)), "text/html")

    def do_POST(self):
        t = now()
        if not self.ok() or self.headers.get("Content-Type") != "application/json":
            return
        q = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/press" and q.get("button") in BUTTONS and state["run"] and (state["press"] is None or state["press"].get("text")):
            p = {"id": "press-" + uuid.uuid4().hex[:12], "run": state["run"], "button": q["button"], "pressed": t}
            send(p["run"], p["id"], "button_pressed", {"button": p["button"]}, t)
            state["press"] = p
            return self.reply({"id": p["id"]})
        if self.path == "/shown" and state["press"] and q.get("id") == state["press"]["id"]:
            p = state["press"]
            p["shown"] = t
            threading.Thread(target=save, args=(dict(p),)).start()
            return self.reply({"sec": round((t - p["pressed"]).total_seconds(), 1)})
        if self.path == "/meeting/decide" and state["run"]:
            return self.reply({"text": decide(q, t)})
        self.reply({"id": None})

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    fi.ft.kql(".create-merge table button_log (press_id:string, run_id:string, button:string, pressed_utc:datetime, received_utc:datetime,"
              " sent_utc:datetime, written_utc:datetime, shown_utc:datetime)")
    threading.Thread(target=watch, daemon=True).start()
    print(f"http://127.0.0.1:{PORT}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Page).serve_forever()

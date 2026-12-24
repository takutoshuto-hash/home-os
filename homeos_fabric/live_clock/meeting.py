"""家族会議の画面（buttons.py の http://127.0.0.1:8765/meeting）。上から順に: 先週の振り返り → 習慣を変えたら → 来週の方針を決める。

数字には出どころの印を付け、混ぜない。
  実際の実績           … ライブの家が暮らした1日ごとの結果（DayResults）。その家も仮想の家
  仮想の家の検証結果   … 習慣を1つだけ変えて、1年を何回も動かした差（Lakehouse の表 knowledge）。良くなる数字も悪くなる数字も全部出す
決めたことは policy_changed として Eventstream に送る。家が確かめて、使い始めたら返事（policy_result）が来る。
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import homeos_live  # noqa: E402,F401
from homeos.lifestyles import CHOICES, JA, USUAL  # noqa: E402
from homeos_live.family_policy import KEEP, PRIORITY, check, habits_ja  # noqa: E402

PLAN = json.loads((Path(__file__).resolve().parents[2] / "homeos" / "homeos" / "plan_1216.json").read_text(encoding="utf-8"))["decide"]
KID_TARGET = 120
hm = lambda m: "－" if m is None else f"{int(m) // 60}:{int(m) % 60:02d}"          # noqa: E731


def rows(cols, rs):
    return [dict(zip(cols, r)) for r in rs]


def review(days: list[dict], keep: dict = PLAN["keep"]) -> list[dict]:
    """先週（いちばん新しい7日）の目標と実績。目標を決めていないものは、実績だけ出す。keep はその週に使っていた守る条件。"""
    w = days[-7:]
    work = [d for d in w if d["workday"]]
    if not w:
        return []
    S = lambda k: sum(d[k] for d in w)                                              # noqa: E731
    kid = [d["kid_min"] for d in work if d["kid_min"] is not None]
    late = sum((d["chores_end"] or 0) > 1320 for d in work)
    easy, most = sum(d["dinner"] in ("simple", "quick") for d in work), keep["easy_dinners"]
    food = sum(d["food_yen"] for d in w if d["weekday"] < 6)
    out = [("子どもと過ごす時間（平日17〜21時の平均）", f"{KID_TARGET}分", f"{sum(kid) / len(kid):.0f}分" if kid else "－", bool(kid) and sum(kid) / len(kid) >= KID_TARGET),
           ("家事が22時を過ぎた平日", f"{keep['late_days']:.0f}日まで", f"{late}日", late <= keep["late_days"]),
           ("簡単な料理と惣菜の夕食（平日）", "" if most is None else f"{most:.0f}日まで", f"{easy}日", None if most is None else easy <= most),
           ("食費（月〜土）", f"{keep['food_week']:,.0f}円まで", f"{food:,.0f}円", food <= keep["food_week"]),
           ("電気代", "", f"{S('elec_yen'):,.0f}円", None), ("家事と買い物", "", f"{(S('chore_min') + S('shopping_min')) / 60:.1f}時間", None),
           ("捨てた食材", "", f"{S('loss_g'):,.0f}g", None), ("手作りの夕食", "", f"{sum(d['dinner'] in ('handmade', 'stock') for d in w)}回", None)]
    return [dict(zip(("item", "target", "actual", "ok"), r)) for r in out]


def keep_of(pol: list[dict], day: str | None) -> dict:
    """その日に使っていた守る条件。方針がまだなければ、既定の値。"""
    used = [p for p in pol if p["ok"] and day and p["from_date"] <= day]
    return {**PLAN["keep"], **{x["what"]: x.get("max") for x in (used[-1]["keep"] or [] if used else []) if x["what"] in KEEP}}


def data(kql, run: str) -> dict:
    days = rows(*kql(f"DayResults('{run}')"))
    news = kql(f"events | where run_id == '{run}' | extend event_type = iff(isnotempty(payload.changed), 'forecast_change', event_type) | where event_type in ('forecast_change', 'late_notice', 'late_notice_mama', 'school_call', 'fever_continues', 'sale_bought', 'food_spoiling')"
               " | summarize arg_min(ingestion_time(), event_type) by event_id | summarize n = count() by event_type")[1]
    try:
        know = rows(*kql("external_table('knowledge') | where study == 'one_habit' | project topic, topic_ja, from_ja, to_value, to_ja, item_ja, unit, diff, diff_low, diff_high, effect, n, n_same, pick_for"))
    except Exception as e:                                         # 表がまだないときも、振り返りと入力は使える
        print("知識の表が読めない:", type(e).__name__, flush=True)
        know = []
    pol = rows(*kql(f"PolicyChanges('{run}') | project policy_id, from_date, priority, keep, habits, ok, why, reason"))
    ok = [p for p in pol if p["ok"]]
    last = days[-1]["date"] if days else None
    return {"run": run, "from": days[-7:][0]["date"] if days else None, "to": last, "warm": sum(d["warm"] for d in days[-7:]), "review": review(days, keep_of(pol, last)), "easy": keep_of(pol, "9999")["easy_dinners"],
            "news": {k: n for k, n in news}, "know": know, "now": ok and f"{PRIORITY.get(ok[-1]['priority'], '')}（{ok[-1]['from_date']} から。習慣: {habits_ja(ok[-1]['habits'] or {})}）",
            "past": [f"{p['from_date']} から {PRIORITY.get(p['priority'], p['priority'])}。習慣: {habits_ja(p['habits'] or {})}" + (f"。{p['reason']}" if p["reason"] else "")
                     + ("" if p["ok"] else f"（使わなかった: {p['why']}）" if p["ok"] is False else "（家の返事待ち）") for p in pol],
            "priority": PRIORITY, "extra": PLAN["extra_week_yen"],
            "habits": [{"key": f"{h}={json.dumps(v)}", "ja": f"{JA[h][0]}: {JA[h][1](USUAL[h])} → {JA[h][1](v)}"} for h in CHOICES for v in CHOICES[h] if v != USUAL[h]]}


def policy(form: dict, today: dt.date) -> tuple[dict | None, str | None]:
    """画面の入力 → policy_changed の中身。形が正しくなければ、理由を返す。"""
    habit, easy = form.get("habit") or "", form.get("easy")
    k, _, v = habit.partition("=")
    try:
        p = {"decided_at": "meeting", "from_date": form["from_date"], "reason": str(form.get("reason") or "")[:200],
             "keep": [{"what": w, "max": m} for w, m in {**PLAN["keep"], "easy_dinners": None if easy == "" else int(easy)}.items() if w in KEEP], "priority": {"what": form["priority"]},
             "habits": {k: json.loads(v)} if habit else {}, "goals": [], "wishes": [], "allow": {"what": "extra_yen", "per": "week", "max": float(form["extra"])}}
    except (KeyError, ValueError, TypeError):
        return None, "入力を確かめてください"
    why = check(p, today)
    return (None, why) if why else (p, None)


PAGE = """<!doctype html><html lang="ja"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>わが家の家族会議</title>
<style>body{font-family:"Segoe UI","Yu Gothic UI",sans-serif;background:#F4F7FA;color:#1F2D3A;max-width:860px;margin:24px auto;padding:0 16px;line-height:1.6}
section{background:#fff;border:1px solid #DDE3E9;border-radius:8px;padding:12px 20px;margin:14px 0}h2{font-size:19px;margin:6px 0}table{border-collapse:collapse;width:100%}
td,th{text-align:left;padding:6px 8px;border-bottom:1px solid #E8EDF2}th{font-size:13px;color:#4A5865}.tag{font-size:12px;background:#E8F1F9;color:#1F5F96;padding:2px 8px;border-radius:10px}
.good{color:#237A48}.bad{color:#B23A26}select,input,button{font:inherit;padding:8px;margin:4px 0;max-width:100%}label{display:block;margin:8px 0}button{background:#1F6FB5;color:#fff;border:0;border-radius:8px;padding:12px 24px;cursor:pointer}
button:disabled{background:#9AA5AF}:focus-visible{outline:3px solid #E08A00}small{color:#5B6873}</style>
<h1>わが家の家族会議</h1><p id="run">読み込んでいます…</p>
<section><h2>1. 先週の振り返り <span class="tag">実際の実績（仮想の家）</span></h2><p id="span"></p><table id="review"></table><p id="news"></p></section>
<section><h2>2. 習慣を1つ変えたら <span class="tag">仮想の家の検証結果</span></h2><label>変えてみる習慣 <select id="habit"><option value="">変えない</option></select></label><div id="know"></div></section>
<section><h2>3. 来週の方針</h2><p id="now"></p><div id="pri"></div><p id="hint"></p><label>そのために、今までどおりより増えてよいお金（週） <input id="extra" type="number" min="0" step="100"> 円</label>
<label>簡単な料理と惣菜の夕食は、平日に週 <select id="easy"><option>0</option><option>1</option><option>2</option><option>3</option><option>4</option><option>5</option><option value="">決めない</option></select> 日まで（金曜の惣菜も数える）</label>
<label>いつから <input id="from" type="date"></label><label>ひとこと（なくてもよい） <input id="reason" size="40" maxlength="200"></label>
<p><small>いつも守ること: 夕食は20:30までに作り始める。平日の家事が22時を過ぎるのは週1日まで、遅くても23:30まで。食費は月〜土で25,000円まで。</small></p>
<button id="go">これで決める</button><p id="out" aria-live="polite"></p><h3>これまでの記録</h3><ul id="past"></ul></section><script>
const $=i=>document.getElementById(i),E=(t,x,c)=>{const e=document.createElement(t);if(x!=null)e.textContent=x;if(c)e.className=c;return e};
const tr=(t,xs)=>{const r=E('tr');xs.forEach(x=>r.append(x instanceof Node?x:E(t,x)));return r};
const NEWS={forecast_change:'予報が変わった',late_notice:'パパが遅くなった',late_notice_mama:'ママが遅くなった',school_call:'学校からお迎えの電話',fever_continues:'熱が続いた',sale_bought:'特売で買いすぎた',food_spoiling:'食材が傷みかけた'};
let D;const num=(x,u)=>(x>0?'+':x<0?'−':'±')+Math.abs(x).toLocaleString('ja-JP',{maximumFractionDigits:1})+u;
const str=j=>j==='true'?'True':j==='false'?'False':JSON.parse(j)+'';
function know(){const box=$('know');box.replaceChildren();const v=$('habit').value;if(!v)return box.append(E('p','今の暮らしのまま続けます。'));
 const[k,j]=v.split('='),to=str(j),rs=D.know.filter(r=>r.topic===k&&r.to_value===to);
 if(!rs.length)return box.append(E('p','この習慣は、まだ試した結果がありません。'));
 const t=E('table');t.append(tr('th',['どの数字が','どう変わる','平均の差','いちばん小さい〜大きい','同じ向き']));
 rs.forEach(r=>t.append(tr('td',[r.item_ja,E('td',r.effect,r.effect==='良くなる'?'good':r.effect==='悪くなる'?'bad':''),num(r.diff,r.unit),num(r.diff_low,r.unit)+' 〜 '+num(r.diff_high,r.unit),r.n+'回のうち'+r.n_same+'回'])));
 box.append(t,E('small','仮想の家で、この習慣だけを変えた1年を'+rs[0].n+'回、同じ天気と予定の「今の暮らし」と比べた差。2つ以上変えたときの効き目は、足し算できません。'))}
function hint(){const box=$('hint');box.replaceChildren();if(!D.know.length)return;const p=document.querySelector('[name=p]:checked').value,k=D.know.find(r=>r.pick_for===p);
 if(!k)return box.append('今回は、変える習慣はありません。仮想の家では、お金の増え方を週'+D.extra.toLocaleString('ja-JP')+'円までにして、「'+D.priority[p]+'」がはっきり良くなる習慣はありませんでした。');
 const b=E('button','この習慣にする'),key=D.habits.find(h=>{const[a,v]=h.key.split('=');return a===k.topic&&str(v)===k.to_value}).key;b.style.padding='4px 12px';b.onclick=()=>{$('habit').value=key;know()};
 box.append('「'+D.priority[p]+'」に合いそうな習慣: '+k.topic_ja+' '+k.from_ja+' → '+k.to_ja+'（'+k.item_ja+'が '+num(k.diff,k.unit)+'）。悪くなる数字は、上の表で確かめてください。 ',b)}
async function load(){D=await(await fetch('/meeting/data')).json();if(!D.run){$('run').textContent='動いている家がありません';$('go').disabled=true;return}
 $('run').textContent='家: '+D.run;$('span').textContent=D.from?D.from+' 〜 '+D.to+(D.warm?'（うち'+D.warm+'日は、ライブの前に早送りで暮らした日）':''):'まだ1日も終わっていません';
 $('review').append(tr('th',['','目標','実績','']));D.review.forEach(r=>$('review').append(tr('td',[r.item,r.target||'－',r.actual,E('td',r.ok==null?'':r.ok?'届いた':'届かなかった',r.ok==null?'':r.ok?'good':'bad')])));
 const n=Object.entries(D.news).map(([k,v])=>(NEWS[k]||k)+' '+v+'回');$('news').textContent='ライブで起きたこと: '+(n.join('、')||'なし');
 D.habits.forEach(h=>{const o=E('option',h.ja);o.value=h.key;$('habit').append(o)});$('habit').onchange=know;know();
 D.past.forEach(x=>$('past').append(E('li',x)));if(!D.past.length)$('past').append(E('li','まだありません'));
 $('now').textContent='今の方針: '+(D.now||'まだ決めていません');$('extra').value=D.extra;$('easy').value=D.easy==null?'':D.easy;const d=new Date(Date.now()+864e5);$('from').value=d.toLocaleDateString('sv-SE');
 const f=E('fieldset');f.append(E('legend','いちばん大事にすること（1つ）'));Object.entries(D.priority).forEach(([k,v],i)=>{const l=E('label'),r=E('input');r.type='radio';r.name='p';r.value=k;r.checked=!i;l.append(r,' '+v);f.append(l)});$('pri').append(f);f.onchange=hint;hint()}
$('go').onclick=async()=>{$('go').disabled=true;$('out').textContent='家に伝えています…';const b={priority:document.querySelector('[name=p]:checked').value,habit:$('habit').value,extra:$('extra').value,easy:$('easy').value,from_date:$('from').value,reason:$('reason').value};
 const r=await(await fetch('/meeting/decide',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b)})).json();$('out').textContent=r.text;$('go').disabled=false};load();
</script></html>"""

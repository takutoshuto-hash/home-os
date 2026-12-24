"""家庭経営ダッシュボード（リアルタイム ダッシュボード）のタイルの KQL。

今ある表を読むだけ。計算の中身（勧め・6つの家）は変えない。
- events: 家から届いた出来事（家の写し house_state・予報 forecast を含む）
- recommendations_live: 司令塔が出した勧め（D の1週間）
- six_days_family / six_vs_a / six_log_family: Lakehouse の6つの家の結果（Eventhouse の外部表）
画面の言葉は、A〜F の記号や内部の言葉を出さず、やさしい名前にする。
"""

D_HOME = "D 家全体＋選び直す（1時間1,000円）"
C_HOME = "C 家全体（1時間1,000円）"
A_HOME = "A 今までどおり"
WEEK = (257, 263)          # 実演の1週間（暦2025の 9/15〜21）
ONE = "calendar == '2025' and seed == 21"     # 実演と同じ家（暦2025・種21）

# 経営方針（家庭が何を目指すか）。両方は、4人家族は D（その場で選び直す）、単身・老夫婦は D が無いので C
GOALS = [("今までどおり", A_HOME, A_HOME),
         ("時間重視", "E 時間だけ（選び直す）", "E 時間だけ（選び直す）"),
         ("お金重視", "F お金だけ（選び直す）", "F お金だけ（選び直す）"),
         ("両方（バランス）", D_HOME, C_HOME)]
_goals = ("datatable(household:string, home:string, goal:string, ord:int)["
          + ", ".join(f"'family', '{d}', '{g}', {i}, 'single', '{o}', '{g}', {i}, 'elderly', '{o}', '{g}', {i}" for i, (g, d, o) in enumerate(GOALS)) + "]")
_goal_rows = f"""let goals = {_goals};
external_table('six_vs_a')
| join kind=inner goals on household, home"""

# 3桁ごとのカンマ（KQL に数の書式が無いので）
_comma = """let comma = (v:long) { let a = abs(v); let s = iff(v < 0, '-', '');
    iff(a < 1000, strcat(s, a), strcat(s, a / 1000, ',', substring(strcat('00', a % 1000), strlen(strcat('00', a % 1000)) - 3, 3))) };"""

# 実演の1週間の勧め（いちばん新しい D の走らせ）
_run = "let run = toscalar(recommendations_live | where isnotnull(context.d) | summarize arg_max(written_utc, run_id) | project run_id);"
_recs = "recommendations_live | where run_id == run"
_week = f"""let wk = external_table('six_days_family') | where {ONE} | where day between ({WEEK[0]} .. {WEEK[1]}) and home in ('{D_HOME}', '{A_HOME}')
    | summarize t = sum(chore_min + shopping_min), y = sum(food_yen + elec_yen) by home
    | summarize d_t = tolong(sumif(t, home == '{D_HOME}')), a_t = tolong(sumif(t, home == '{A_HOME}')),
                d_y = tolong(round(sumif(y, home == '{D_HOME}'))), a_y = tolong(round(sumif(y, home == '{A_HOME}')));"""

Q = {}

# ---- 1ページ目 わが家の経営ダッシュボード
Q["card_time"] = f"""{_comma}
{_week}
wk | extend s = a_t - d_t
| project ['値'] = strcat(iff(s >= 60, strcat(s / 60, '時間'), ''), iff(s % 60 > 0, strcat(s % 60, '分'), ''), 'の余裕'),
          ['説明'] = strcat('家事と買い物 ', comma(a_t), '分 → ', comma(d_t), '分（今までどおりと比べて）')"""

Q["card_yen"] = f"""{_comma}
{_week}
wk | extend s = a_y - d_y
| project ['値'] = strcat(comma(s), '円の節約'),
          ['説明'] = strcat('食費と電気代 ', comma(a_y), '円 → ', comma(d_y), '円（今までどおりと比べて）')"""

Q["quadrant"] = f"""// お金と時間の4象限（4人家族・10年の平均、1週間あたり）。横＝お金の増減、縦＝時間の余裕（上ほど余裕）
{_goal_rows}
| where household == 'family' | order by ord asc
| project ['お金の増減（円／週）'] = round(d_paid), ['時間の余裕（分／週）'] = round(-d_time, 1), ['経営方針'] = goal"""

Q["best"] = f"""// 今週の経営判断: いちばん効いた1件（お金＋1時間1,000円×時間がいちばん小さい）
{_run}
{_recs} | extend o = options[0]
| extend score = todouble(o.d_yen) + todouble(o.d_time) * 1000.0 / 60, dt = todouble(o.d_time), dy = todouble(o.d_yen)
| order by score asc, seq asc | take 1
| project r = pack_array(
    pack('項目', '出来事', '内容', strcat(format_datetime(datetime(2025-01-01) + day * 1d + minute * 1m, 'M/d HH:mm'), '　', ['title'])),
    pack('項目', '提案', '内容', chosen_label),
    pack('項目', '見込み', '内容', strcat(iff(dt < 0, strcat('時間 ', tolong(-dt), '分の余裕'), iff(dt > 0, strcat('時間 ', tolong(dt), '分ふえる'), '時間 変わらず')),
                                     '・', iff(dy < 0, strcat('お金 ', tolong(-dy), '円の節約'), iff(dy > 0, strcat('お金 ', tolong(dy), '円ふえる'), 'お金 変わらず')))))
| mv-expand r | evaluate bag_unpack(r) | project ['項目'], ['内容']"""

Q["counts"] = f"""{_run}
let ev = toscalar(events | where run_id == run | count);
let n = toscalar({_recs} | count);
let keep = toscalar({_recs} | where chosen == 'keep' | count);
print r = pack_array(pack('項目', '今週の出来事', '件数', strcat(ev, '件')), pack('項目', '経営判断', '件数', strcat(n, '件')),
                     pack('項目', 'うち「今のまま」', '件数', strcat(keep, '件')))
| mv-expand r | evaluate bag_unpack(r) | project ['項目'], ['件数']"""

# ---- 2ページ目 リアルタイム経営判断
Q["recs"] = f"""// 勧め7件。「そのとき届いていたデータ」は、勧めの時刻までに届いていた家の写し（house_state）と予報（forecast）から
{_run}
let st = events | where run_id == run and event_type == 'house_state'
    | project ts = occurred_at, stock_g = tolong(payload.summary.stock_g), dinner = tostring(payload.summary.dinner), laundry = tostring(payload.summary.laundry);
let fc = events | where run_id == run and event_type in ('forecast', 'forecast_tomorrow')
    | project tf = occurred_at, fk = event_type, rain = toint(round(todouble(array_sort_desc(payload.rain_p)[0]) * 100));
let r = {_recs} | extend o = options[0];
r | join kind=leftouter (r | project seq, t, k = 1 | join kind=inner (st | extend k = 1) on k | where ts <= t | summarize arg_max(ts, stock_g, dinner, laundry) by seq) on seq
  | join kind=leftouter (r | project seq, t, k = 1 | join kind=inner (fc | extend k = 1) on k | where tf <= t | summarize arg_max(tf, rain) by seq) on seq
| order by seq asc
| project ['いつ'] = format_datetime(datetime(2025-01-01) + day * 1d + minute * 1m, 'M/d HH:mm'),
    ['届いた連絡'] = ['title'],
    ['提案'] = chosen_label,
    ['時間（分）'] = todouble(o.d_time), ['お金（円）'] = round(todouble(o.d_yen)),
    ['比べた数'] = toint(o.n_choices),
    ['提案まで（秒）'] = round((written_utc - trigger_sent_utc) / 1s, 1),
    ['冷蔵庫（kg）'] = round(stock_g / 1000.0, 1),
    ['夕食の予定'] = case(dinner == 'handmade', '手作り', dinner == 'simple', '簡単な料理', dinner == 'out', '外食', dinner),
    ['洗濯'] = case(laundry == 'none', 'まだ', laundry == 'wash', '洗濯中', laundry == 'dryer', '乾燥機', laundry == 'done', '済み', laundry),
    ['予報の雨（%）'] = rain"""

Q["latest"] = f"""{_run}
let lastev = toscalar(events | where run_id == run | summarize max(EventEnqueuedUtcTime));
let sp = {_recs} | summarize mn = min((written_utc - trigger_sent_utc) / 1s), mx = max((written_utc - trigger_sent_utc) / 1s);
sp | project r = pack_array(
    pack('項目', '最後に届いた出来事（日本時間）', '値', format_datetime(lastev + 9h, 'yyyy/MM/dd HH:mm:ss')),
    pack('項目', '連絡が届いてから提案まで', '値', strcat('最短 ', round(mn, 1), '秒・最長 ', round(mx, 1), '秒')))
| mv-expand r | evaluate bag_unpack(r) | project ['項目'], ['値']"""

# ---- 3ページ目 家庭の経営シミュレーション（_household で家庭を選ぶ）
Q["sim"] = f"""// 経営方針ごとの1週間あたりの時間とお金（10年の平均）
{_goal_rows}
| where household == _household | order by ord asc
| project ['経営方針'] = goal, ['時間（分）'] = round(['time']), ['お金（円）'] = round(paid),
          ['時間の余裕'] = round(-d_time, 1), ['お金の増減'] = round(d_paid),
          ['決まりを破った回数'] = round(broken, 2)"""

Q["sim_quadrant"] = f"""{_goal_rows}
| where household == _household | order by ord asc
| project ['お金の増減（円／週）'] = round(d_paid), ['時間の余裕（分／週）'] = round(-d_time, 1), ['経営方針'] = goal"""

Q["decide"] = """// 決め方の比べ（4人家族）: 家事ごとに別々に決めるか、家全体で決めるか。今までどおりとの差
datatable(home:string, way:string, ord:int)['B 別々に良くする', '家事ごとに別々に決める', 0, 'C 家全体（1時間1,000円）', '家全体で決める（1時間1,000円）', 1]
| join kind=inner (external_table('six_vs_a') | where household == 'family') on home
| order by ord asc
| project ['決め方'] = way, ['時間の余裕（分）'] = round(-d_time, 1), ['お金の増減（円）'] = round(d_paid)"""

# ---- 4ページ目 経営判断の検証
Q["check"] = f"""// 答え合わせ（合計だけ）。見込み＝勧めの見込みの和。実際＝その場で選び直す家と、選び直さない家（家全体で決める）の差
{_run}
let wk = {_recs}
    | summarize et = sum(todouble(options[0].d_time)), ey = sum(todouble(options[0].d_yen)), n = count(), m = countif(changed);
let d = external_table('six_days_family') | where {ONE} | where home in ('{D_HOME}', '{C_HOME}');
let wa = d | where day between ({WEEK[0]} .. {WEEK[1]})
    | summarize t = sumif(chore_min + shopping_min, home == '{D_HOME}') - sumif(chore_min + shopping_min, home == '{C_HOME}'),
                y = sumif(food_yen + elec_yen, home == '{D_HOME}') - sumif(food_yen + elec_yen, home == '{C_HOME}');
let counted = d | where home == '{D_HOME}' and tobool(in_weeks) | distinct day;
let ya = d | where tobool(in_weeks)
    | summarize t = sumif(chore_min + shopping_min, home == '{D_HOME}') - sumif(chore_min + shopping_min, home == '{C_HOME}'),
                y = sumif(food_yen + elec_yen, home == '{D_HOME}') - sumif(food_yen + elec_yen, home == '{C_HOME}');
let ye = external_table('six_log_family') | where {ONE} | where home == '{D_HOME}' and isnotempty(chosen) and chosen != 'keep'
    | join kind=inner counted on day
    | summarize et = sum(todouble(exp_d_time)), ey = sum(todouble(exp_d_yen)), n = count();
let judge = (e:real, a:real) {{ iff(abs(e - a) <= abs(a) * 0.1, '当たり', '外れ（改善が必要）') }};
union
 (wk | extend k = 1 | join (wa | extend k = 1) on k | project ['期間'] = strcat('この週（判断', n, '件）'), o = 1, et, t, ey, y),
 (ye | extend k = 1 | join (ya | extend k = 1) on k | project ['期間'] = strcat('1年（行動を変えた判断', n, '件）'), o = 2, et, t, ey, y)
| order by o asc
| project ['期間'], ['時間の見込み（分）'] = round(et), ['時間の実際（分）'] = round(t), ['時間は'] = judge(et, t),
          ['お金の見込み（円）'] = round(ey), ['お金の実際（円）'] = round(y), ['お金は'] = judge(ey, y)"""

Q["overlap"] = f"""{_run}
events | where run_id == run | summarize n = count(), u = dcount(event_id)
| project r = pack_array(pack('項目', '届いた出来事', '値', strcat(n, '件')), pack('項目', '重なり（同じ出来事が2回）', '値', strcat(n - u, '件')))
| mv-expand r | evaluate bag_unpack(r) | project ['項目'], ['値']"""

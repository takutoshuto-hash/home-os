# Home OS 本番の Fabric と画面（homeos_fabric）

担当: Fabric と画面。小さい版（[poc_small](../poc_small/README.md)）の流れを、本番の仮想の家とエンジン（[homeos](../homeos/README.md)）に広げたもの。
天気の出典：気象庁ホームページ「過去の気象データ・ダウンロード」（https://www.data.jma.go.jp/risk/obsdl/index.php）を加工して作成。予報は、観測から作った仮想のもので、実際に発表された予報ではない。
`poc_small/` と `homeos/` は書き換えずに import して使う。作り直しの手順は「作り直しの手順書_2026-12-22.md」にある。

## 流れ（ライブの1日）
```
仮想の家（手元 live_day.py。homeos の House）
   │ 家の出来事（予報・お迎えの電話・遅くなる連絡・野菜の傷み・特売・発電）
   │ ＋ house_state（場面になりうる5分の、家の状態の写し。見えていることだけ）＋ meter（15分ごとの電気）
   ▼
Eventstream es_homeos ──▶ Eventhouse eh_homeos の表 events
                                │ KQL SceneTriggers（場面のきっかけの候補）
                                ▼
                     ノートブック nb_homeos_live（司令塔）
                       写しから家を作り直す → scenes.Watcher で場面を決める
                       → engine.recommend で「このままだと／こうすると」を比べる → 家族への一言
                                │
                                ▼
                     表 recommendations_live ──▶ 仮想の家が読んで、選んだ行動を反映（家族が選んだとみなす）
```
| 役割 | どこで | なぜそこか |
|---|---|---|
| 家の出来事を受ける | Eventstream | 届く順番も遅れもばらばらなイベントを1か所で受ける（小さい版と同じ） |
| 場面のきっかけの候補 | Eventhouse（KQL `SceneTriggers`） | 出来事と家の状態の要約だけで分かること（5時の予報・外に干している日の雨予報・お迎えの電話・遅くなる連絡・傷み・特売・蓄電池が6割未満で明日の予報）を数秒で拾う |
| 場面を決める・未来を比べる | ノートブック（Python） | 明日の発電の見積もりや「同じ日に2回出さない」、10通りの未来を数日先まで走らせる計算は、手元と同じ Python をそのまま使う |
| 1年の成績表 | Lakehouse `lh_homeos` | 3つの暦 × 4つの暮らし方 × 365日の成績を表にして、Power BI かノートブックで見る |

### 3つの家族
主役はファミリー（共働き＋子2人）。`--household single`（独身）・`elderly`（老夫婦）で、同じ仕組みのまま家族の設定（homeos の `single.json`・`elderly.json`）だけを替えて流せる。
- run_id は `home-s1-d247-…`（ファミリー）／`home-single-s1-d293-…`／`home-elderly-s1-d215-…`。`run_start` の `household` で、ノートブックは家族の設定を選ぶ。
- その家だけの場面: 独身の「急な飲み会・残業」（`drink_notice`）、老夫婦の「子や孫が夕食に来る」（`guests_notice`）。KQL の SceneTriggers にも足した。
- 蓄電池のない家（独身・老夫婦）は「今日の段取り」を出さない（year.run と同じ）。

### 家の状態の写し（house_state）
本番のエンジンは家そのもの（冷蔵庫の中身・蓄電池・今日の段取り）を写して未来を走らせる。だから、きっかけのイベントだけでなく、**場面になりうる5分の終わりに、家の状態の写しを1件送る**（JSON 約7KB）。
写しには本当のこと（先の天気・まだ来ていない帰宅・まだ呼ばれていない発熱・本当の日持ち・特売に出会うか）を入れない（[snapshot.py](homeos_live/snapshot.py)）。

**確かめたこと（12/15・手元）**: 写しから戻した家でも、元の家と同じ勧め・同じ点数の並びになる（エンジン修正前に seed 1 の1年・474場面で確認。修正後はテストで40日分の全場面を毎回確認）。エンジンが見えていることだけで判断していることの裏付けにもなる。
**今日の天気の種類も渡さない（12/15）**: 照合で、エンジン（`engine.sample_future`）が今日の本当の天気の種類（晴れ・曇り・雨）を読んでいたことが分かった。担当2が直し（予報から引いた今日の天気で決める）、写しでも渡さなくした（`snapshot.KIND_VISIBLE = False`、`kind` は空）。直したあとの照合は下の「結果」。

## 動かし方（手元・Fabric なし）
```powershell
cd <このリポジトリ>\homeos_fabric
$env:PYTHONIOENCODING="utf-8"
python live_day.py --seed 1 --local                    # ライブの日（ファミリー 247日目）を手元で。year.run の同じ日と点数・行動が一致するか
python live_day.py --household single --seed 1 --local # 独身（293日目: 野菜の傷み・急な飲み会）
python live_day.py --household elderly --seed 1 --local # 老夫婦（215日目: 子や孫が夕食に来る・外干しのあと雨）
python live_day.py --seed 1 --day 0 --days 362 --local # 1年の照合（約4分）
python -m unittest discover -s tests -t .              # テスト8件（約2分）
python lakehouse\prepare.py                            # 1年分を Lakehouse 用の CSV 5つに
python powerbi\charts.py                               # Pro が無いときの図
python notebook\build.py                               # ノートブックの中身（確認用の .ipynb）
```
`--local` は、Eventstream と Eventhouse の代わりに手元の置き場（`LocalStore`）を使い、KQL と同じ規則（[triggers.py](homeos_live/triggers.py)）できっかけを拾い、ノートブックと同じ司令塔（[controller.py](homeos_live/controller.py)）を遅れゼロで動かす。

**結果（12/15・エンジン修正と独身・老夫婦の追加のあと）**: 手元の流れで、3つの家族（ファミリー・独身・老夫婦）× 3つの暦（seed 1・2・3）の9通りすべてで、0〜361日目（各362日）の毎日の点数と、選んだ行動（ファミリー 459〜471件、独身 35〜55件、老夫婦 40〜66件）が year.run と一致した（`results/local_<家族>_s<N>_d0_year.json`）。写しの `kind` は空（`KIND_VISIBLE = False`）のまま。

## 中身
| ファイル | 役割 |
|---|---|
| [live_day.py](live_day.py) | ライブの1日。`--local`（手元）／`--fabric`（Eventstream に送り、recommendations_live を読む）。`--pace wait`（早送り＋場面の5分だけ待つ）／`live`（1日＝1時間） |
| [homeos_live/home.py](homeos_live/home.py) | 仮想の家の側。前の日まで手元で早送り → ライブの日は5分ごとにイベントを出し、届いた勧めを反映 |
| [homeos_live/snapshot.py](homeos_live/snapshot.py) | 家の状態の写し（見えていることだけ）と、写しから家を作り直す |
| [homeos_live/triggers.py](homeos_live/triggers.py) | KQL の SceneTriggers と同じ規則（手元用・テスト用） |
| [homeos_live/controller.py](homeos_live/controller.py) | 司令塔（ノートブックで動く部分）と手元の置き場 |
| [homeos_live/fabric_loop.py](homeos_live/fabric_loop.py) | ノートブックのループ（Eventhouse を REST で読み書き。requests だけ） |
| [kql/setup.kql](kql/setup.kql) | 関数 LiveStates・SceneTriggers・LiveTimeline・LiveMeter、表 recommendations_live |
| [notebook/build.py](notebook/build.py) | ノートブック nb_homeos_live を作る（homeos と homeos_live を埋め込む） |
| [tools.py](tools.py) | Fabric の操作（小さい版の道具を呼ぶ＋ノートブック・確かめ） |
| [lakehouse/](lakehouse/schema.md) | 1年分の表の形（schema.md）・まとめる道具（prepare.py）・Delta にする1セル（load_tables.py） |
| [spark/案.md](spark/案.md) | 1年分の大きな比較を Spark で回す案 |
| [homeos_live/outcomes.py](homeos_live/outcomes.py) | 作りものの天気のライブの、見込みと結果を `ledger_live` に残す |
| [homeos_live/clock_home.py](homeos_live/clock_home.py)・[live_clock/home_notebook.py](live_clock/home_notebook.py) | 本物の時計と東京の天気で動く家（Fabric の `nb_homeos_home`）。止まっても続きから |
| [homeos_live/verify.py](homeos_live/verify.py) | ライブの勧めと手元の計算の一致（何件中何件） |
| [live_clock/seconds.py](live_clock/seconds.py)・[live_clock/day_check.py](live_clock/day_check.py) | 秒数の集計／1日止まらなかったかの確かめ |
| [方針の受け口_2026-12-15.md](方針の受け口_2026-12-15.md)・[kql/policy.kql](kql/policy.kql) | 家族会議の方針を出来事として送る形と、見る関数（方針・1日ごとの実績・5つの表示） |
| [homeos_live/family_policy.py](homeos_live/family_policy.py)・[live_clock/meeting.py](live_clock/meeting.py) | 方針を確かめて家と司令塔に入れるところ／会議の画面（`python live_clock/buttons.py` のあと http://127.0.0.1:8765/meeting） |
| [lakehouse/knowledge.py](lakehouse/knowledge.py)・[lakehouse/deploy_knowledge.py](lakehouse/deploy_knowledge.py) | 知識の表 `knowledge`。担当2の CSV から作り、Eventhouse からは外部表で読む。12/16 に本番の240行（コードは e16296b）から作った299行が入っている。1,000通りと45家族は前の計算のままなので入れていない（回し直したら `--all`） |
| [homeos_live/turn.py](homeos_live/turn.py)・[live_clock/schedule.py](live_clock/schedule.py) | 家と司令塔をいつも1つだけ動かす決まり／30分ごとの予定を入れる・外す（まだ入れていない） |
| [live_clock/compare_cols.py](live_clock/compare_cols.py) | 画面の「比べた未来」の列の一覧（差し替えはここだけ） |
| [powerbi/画面案.md](powerbi/画面案.md) | 見せる画面の案（1年の成績表・場面の記録・ライブの1日）。charts.py は Pro が無いときの図 |
| [tests/test_live.py](tests/test_live.py) | 写しで勧めが変わらない／本当のことが写しに入らない／ライブの流れが year.run と一致／届く順番がばらばらでも一致／KQL の候補が場面を全部含む／イベントの形／ノートブックの中身だけで動く |

## 弱い所・まだ試していないこと
- Fabric の上ではまだ動かしていない（F2 を動かす前の準備まで）。KQL の関数は手元では動かせないので、RUN.md B6 の `check-triggers` で Python の規則と同じか確かめる。
- 場面の5分だけ時計を止めて勧めを待つ（`--pace wait`）。本当の家では時計は止まらない。小さい版と同じく「仮想の1日＝1時間」で流す `--pace live` も用意した（場面の5分は12.5秒あるので、10秒以内に届けば同じ判断になる）。
- 時計を止めるかどうかを決めるのに、家の側の操作の一覧（場面が出たか）を使っている。判断には使っていない。
- house_state は場面になりうる5分ごとに1件（1日に十数件・約7KB）。家を何軒も束ねるなら、写しを毎回送らず差分にする必要がある。
- Activator・パイプラインからのノートブックの起動は試していない（小さい版と同じく、ノートブックを動かしたままにして2秒ごとに見る）。

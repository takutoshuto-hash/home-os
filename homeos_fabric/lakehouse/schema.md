# Lakehouse `lh_homeos` の表の形（1年分）

元は `homeos/out/seed<N>/`（ファミリー）と `homeos/out/single/seed<N>/`・`homeos/out/elderly/seed<N>/` の CSV（担当2が作る）。`python lakehouse/prepare.py` で、家族の種類（household）・暦（seed）・暮らし方（mode）を列にして縦に積み、`lakehouse/upload/` に5つの CSV を作る。
**homeos を回し直したら、prepare.py も回し直す**（数字が古いまま載らないように）。

置き場: Lakehouse の `Files/homeos/` に5つを上げる → 表（Delta）にする（RUN.md の手順 L）。

| 表 | 1行 | 行数（3つの家族・3つの暦） | 主な列 |
|---|---|--:|---|
| `daily` | 1つの家族 × 1つの暦 × 1つの暮らし方 × 1日 | 8,760（365日 ×（ファミリー4＋独身2＋老夫婦2）× 暦3） | household, household_ja, seed, mode, mode_ja, day, date, weekday, weather, 電気（solar_kwh・buy_kwh・buy_evening_kwh・elec_yen・soc_end）, 食（food_yen・grocery_yen・quick_yen・loss_g_person・dinner）, 家事（chore_min・shopping_min）, 洗濯（wet・dryer_used・indoor）, 理想（ideal_*）, 理想との差（gap_*）, score, scenes, actions, daily_plan |
| `scenes` | 1つの場面（提案なしは「このまま」を選んだ記録） | 約2,350 | household, household_ja, seed, mode, day, date, time, no, scene, scene_ja, action, label, options, gain_yen, win_rate, compute_s, message |
| `truth` | 1つの家族 × 1つの暦 × 1日の本当のこと（答え合わせ用） | 3,285 | household, household_ja, seed, day, date, weather, rain_hours, surprise_rain, husband_return, late_notice, wife_return, fever, spoil, sale, drink_notice・guests（独身・老夫婦だけ。ファミリーは空） |
| `monthly_compare` | 1つの家族 × 1つの暦 × 1か月（提案なし／Home OS を横に並べた形） | 108 | household, household_ja, seed, month, baseline_*, homeos_* |
| `summary` | 1つの家族 × 1つの暦 × 1つの暮らし方の1年の要約 | 24 | household, household_ja, seed, mode, elec_yen_month, food_yen_month, chore_min_day, loss_g_person_day, wet_days, score_day, scenes, changed |

- household: `family`（ファミリー・主役）/ `single`（独身）/ `elderly`（老夫婦）。`household_ja` は画面の凡例用。天気と予報は同じ seed なら3つの家族で同じ暦、人の予定と食材の出来事は家族ごとに違う（homeos の compare_households.md）。
- しっかり者（careful・careful_homeos）はファミリーだけ。
- mode: `baseline`（今までどおり）/ `careful`（しっかり者）/ `homeos`（Home OS）/ `careful_homeos`（しっかり者＋Home OS）。`mode_ja` は画面の凡例用。
- 型（load_tables.py のとき）: date は日付、seed・day・回数は整数、`workday` などは真偽、ほかの数は小数。画面の「テーブルに読み込む」を使う場合は型が自動で決まるので、Power BI 側で date を日付型に直す。
- 列名は英数字だけ（Delta の列名で困らないように）。中身の日本語（場面の文・選んだ行動）はそのまま。
- `daily` を主役にする。月ごとの値は Power BI で `daily` から集計できるので、`monthly_compare` は記事の表と突き合わせる確認用。

## ライブの1日（Eventhouse 側。Lakehouse には入れない）
| 表・関数 | 中身 |
|---|---|
| `events`（Eventstream の宛先。小さい版と同じ表） | 家のイベント（`house_state`・`meter`・予報・連絡・特売など）。run_id が `home-` で始まるのが本番 |
| `recommendations_live` | 司令塔が書いた勧め（場面・このままだと／こうすると の options・家族への一言・秒数） |
| `LiveTimeline(run)` / `LiveMeter(run)` | 画面用に整えた形（きっかけ→勧めの秒数／15分ごとの電気と蓄電池） |

1年の成績（Lakehouse）とライブの1日（Eventhouse）を同じ画面に並べたいときは、Eventhouse の「OneLake で使えるようにする」（OneLake availability）を入れると、Lakehouse からショートカットで読める。今回は必須にしない（手順が増えるので、時間が余ったら）。

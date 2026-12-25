# Home OS — 企業のデータ経営を、家庭へ

Microsoft Fabric で、仮想の家庭の「時間とお金」を経営する仕組みです。
Zenn の Microsoft Fabric 記事投稿コンテストの応募記事のコードと手順を置いています。

記事: https://zenn.dev/takutoshuto/articles/89b04cf2429644

登場する家庭は仮想の家庭で、数字はすべてシミュレーションの結果です。実在の家庭の記録は入っていません。

## できること

- 仮想の家（手元の PC）の出来事を Eventstream で受け、Eventhouse にためる。
- KQL で「帰りが遅い」「予報が変わった」などの場面を拾い、ノートブックで取れる行動を比べて、数秒で提案を返す。
- 経営方針（今までどおり／時間重視／お金重視／バランス重視）ごとに、1年の暮らしをノートブックで試し、Lakehouse に置く。
- リアルタイム ダッシュボード「わが家の経営会議」で、今の出来事と長い目の試算を並べて見る。

## フォルダ

| 場所 | 中身 |
|---|---|
| `homeos_fabric/` | Fabric の道具と手順。`rebuild.py`（構成を作る）、`six/`（方針ごとの1年を試す）、`live_day.py`（1週間の実演）、`kql/`、`dashboard/` |
| `homeos_fabric/engine/00720da/` | 仮想の家とエンジン（記事の数字を出した版。78ファイル）。気象庁の観測を加工した天気のデータを含む |
| `poc_small/` | Fabric へのサインインと接続の道具 |
| `results/` | 記事で使った結果の表と、結果を見る前に決めた設計 |
| `取り直しの設計_2026-12-22.md` | 比べる家の種類、習慣の選び方、判定の線。結果を見る前に決めたもの |

## 前もって要るもの

- Microsoft Fabric の試用の容量（有料の容量は使いません。道具は、試用の容量でなければ止まります）
- Python 3.12
- ライブラリ: `azure-eventhub` `azure-identity` `azure-kusto-data` `requests`

```powershell
pip install azure-eventhub azure-identity azure-kusto-data requests
```

## 動かし方

1. `poc_small/fabric_local.example.json` を `poc_small/fabric_local.json` という名前で写し、テナント ID と、新しく作るワークスペースの名前を入れます。キーやパスワードは入れません。サインインは、初回だけブラウザが開きます。
2. 次の順に動かします。

```powershell
cd homeos_fabric
python engine\bundle.py check            # 同梱したエンジンが元と同じか（「MANIFEST と同じ 78/78」）
python rebuild.py                        # ワークスペースの中身を作る（約2分半）
python six\six_fabric.py deploy small    # 1年の暮らしを試すノートブックを作る（小さい版・8本）
python six\six_fabric.py run             # 動かす（約5分）
python six\six_fabric.py compare         # 手元の計算と比べる →「同じ 8/8」
```

1週間の実演と、10年ぶん（380本）の回し方、つまずいた所は `homeos_fabric/作り直しの手順書_2026-12-22.md` にあります。

Windows でこのリポジトリを取るときは、改行を変えない設定にしてください（`git config core.autocrlf false`）。改行が変わると、最初の確かめが 78/78 になりません。

## データの出典

- 天気: 気象庁「過去の気象データ・ダウンロード」東京の1時間ごとの値。出典：気象庁ホームページ（https://www.data.jma.go.jp/risk/obsdl/index.php ）。同梱のファイルは、これを加工して作成したものです。
- 暮らしの数字: 総務省統計局「家計調査」「社会生活基本調査」「消費者物価指数」、厚生労働省「毎月勤労統計調査」、環境省「家庭部門のCO2排出実態統計調査」、環境省・消費者庁の食品ロス量の推計を加工して作成しました。統計に無い部分は、仮の値です。それぞれの出どころは `homeos_fabric/engine/00720da/homeos/homeos/` の `family.json`・`single.json`・`elderly.json` の `_src` に書いてあります。

## 注意

- 中の文書やコードのコメントには、作っている途中のメモがそのまま残っています。
- ライセンス: MIT（LICENSE を見てください）。同梱の天気のデータは気象庁の観測を加工したもので、使うときは上の出典の書き方に従ってください。

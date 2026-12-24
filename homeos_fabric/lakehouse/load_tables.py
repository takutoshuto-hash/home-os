# Lakehouse lh_homeos の Files/homeos/*.csv を Delta の表にする（Fabric の Python ノートブック・Spark なしで1セル）。
# 画面の「テーブルに読み込む」（Load to Tables）で足りるなら、これは使わなくてよい（RUN.md の手順 L）。
# ノートブックの左の「Lakehouse」で lh_homeos を既定（default）にしてから実行する。
# 型は schema.md のとおり。日付は date、数は double / bigint、真偽は boolean に直す。
import pandas as pd
from deltalake import write_deltalake

BASE = "/lakehouse/default"
INT = {"seed", "day", "no", "weekday", "wet", "dryer_used", "indoor", "outdoor_dry", "quick_dinners", "days",
       "rain_hours", "stock_g", "wet_days", "dryer_days", "scenes", "changed"}
BOOL = {"workday", "husband_eats_out"}
DATE = {"date"}
TABLES = ["daily", "scenes", "truth", "monthly_compare", "summary"]

for name in TABLES:
    df = pd.read_csv(f"{BASE}/Files/homeos/{name}.csv", dtype=str, keep_default_na=False)
    for c in df.columns:
        if c in DATE:
            df[c] = pd.to_datetime(df[c]).dt.date
        elif c in BOOL:
            df[c] = df[c].map({"True": True, "False": False})
        elif c in INT:
            df[c] = pd.to_numeric(df[c], errors="coerce").astype("Int64")
        else:
            num = pd.to_numeric(df[c], errors="coerce")
            if num.notna().sum() == (df[c] != "").sum() and (df[c] != "").any():
                df[c] = num.astype("float64")
    write_deltalake(f"{BASE}/Tables/{name}", df, mode="overwrite", schema_mode="overwrite")
    print(name, len(df), "行", list(df.dtypes.astype(str).items())[:6], "...")

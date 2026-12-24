"""小さい版の共通の数字と、発電量の計算式。

ここの数字はすべて仮の設定（実在の家庭や料金表ではない）。
"""
import math

# 時間（分）。仮想の1日 = 1440分。早送りは「仮想の1日 = 本当の1時間」= 24倍。
DAY_MIN = 1440
STEP_MIN = 5                 # 観測の間隔（仮想の5分）
SPEED = 24                   # 仮想の時間 / 本当の時間

# 住宅設備（冬の大分くらいを想定した仮の値）
SOLAR_KW = 5.0               # 太陽光の容量
SUNRISE = 7 * 60             # 07:00
SUNSET = 17 * 60             # 17:00
PEAK_RATIO = 0.75            # 冬の昼の最大出力の割合

# 電気料金（仮）
BUY_YEN = 31.0               # 買う電気 1kWh
SELL_YEN = 10.0              # 売る電気 1kWh

# 洗濯
WASH_MIN = 60                # 洗濯機の1回
WASH_KW = 0.5
DRYER_MIN = 120              # 乾燥機
DRYER_KW = 1.0
OUTDOOR_DRY_MIN = 300        # 外干しに要る時間（雨なし・日中）
OUTDOOR_END = 16 * 60        # 外干しは16:00までに取り込む
HANG_MIN = 10                # 干す・取り込む手間（分）
REDRY_EXTRA_MIN = 20         # 雨で濡れたときの追加の手間（分）

DRYER_CHORE_MIN = 5          # 乾燥機に入れる・出す手間（分）

# 家族の方針（仮）
YEN_PER_MIN = 3.0            # 家事の手間1分を円に換算する重み
DRYER_PREF_YEN = 40.0        # 乾燥機より外干しが好き（衣類の傷み・好み）を円に換算


def clear_sky_kw(minute_of_day: int) -> float:
    """雲がないときの発電量（kW）。"""
    if minute_of_day <= SUNRISE or minute_of_day >= SUNSET:
        return 0.0
    x = (minute_of_day - SUNRISE) / (SUNSET - SUNRISE)
    return SOLAR_KW * PEAK_RATIO * math.sin(math.pi * x)


def solar_kw(minute_of_day: int, cloud: float) -> float:
    """雲の量（0〜1）を入れた発電量（kW）。"""
    return clear_sky_kw(minute_of_day) * (1.0 - 0.8 * cloud)


def base_load_kw(minute_of_day: int) -> float:
    """洗濯以外の家の電気（kW）の平均の形。"""
    h = minute_of_day / 60
    if 6.5 <= h < 8.5:
        return 1.1
    if 18 <= h < 22:
        return 1.4
    if 8.5 <= h < 18:
        return 0.45
    return 0.3


def energy_cost_yen(load_kw: float, gen_kw: float, minutes: int) -> float:
    """その時間の電気代（売電はマイナス）。"""
    net = (load_kw - gen_kw) * minutes / 60
    return net * BUY_YEN if net > 0 else net * SELL_YEN

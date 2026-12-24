"""独身の夕食に勧める簡単なレシピ（1人分・10〜20分・材料3つまで・自作）。

量・時間・手順は自分で決めたもの [推測]。ほかのサイトからは写していない。
ご飯・乾麺・調味料は家にあるものとする（1回 cook.staple_yen 円）。need は冷蔵庫の在庫の分け方に合わせた量（g）:
veg=野菜、meat=肉・魚、other=卵・乳製品・豆腐など。minutes は慣れていない人の、切る〜盛るまでの時間。
"""
RECIPES = [
    {"id": "pork_cabbage", "name": "豚こまとキャベツのみそ炒め丼", "minutes": 15, "items": ["豚こま", "キャベツ"],
     "need": {"meat": 100, "veg": 100}, "how": "豚肉を炒め、ちぎったキャベツを足し、みそと砂糖と酒を混ぜてからめ、ご飯にのせる"},
    {"id": "egg_rice", "name": "ねぎ卵チャーハン", "minutes": 10, "items": ["卵", "ねぎ"],
     "need": {"other": 100, "veg": 30}, "how": "卵とご飯を混ぜてから炒め、刻んだねぎとしょうゆを入れる"},
    {"id": "tofu_pork", "name": "ひき肉と豆腐のピリ辛煮", "minutes": 15, "items": ["ひき肉", "豆腐", "ねぎ"],
     "need": {"meat": 80, "other": 150, "veg": 30}, "how": "ひき肉を炒め、水・みそ・豆板醤を入れ、豆腐をくずして5分煮る"},
    {"id": "chicken_steam", "name": "鶏肉ともやしのレンジ蒸し", "minutes": 12, "items": ["鶏肉", "もやし"],
     "need": {"meat": 120, "veg": 100}, "how": "耐熱皿にもやしと薄く切った鶏肉を重ね、酒をふって火が通るまでレンジにかけ、ポン酢で食べる"},
    {"id": "soy_udon", "name": "肉野菜うどん", "minutes": 12, "items": ["豚こま", "白菜や青菜"],
     "need": {"meat": 60, "veg": 100}, "how": "めんつゆで肉と野菜を煮て、うどんを入れて温める"},
    {"id": "tomato_egg", "name": "トマトと卵のふわふわ炒め", "minutes": 10, "items": ["トマト", "卵"],
     "need": {"veg": 120, "other": 100}, "how": "卵を半熟で取り出し、トマトを炒めてから戻し、塩と少しの砂糖で味をつける"},
    {"id": "salmon_foil", "name": "鮭ときのこのホイル焼き", "minutes": 20, "items": ["鮭", "きのこ"],
     "need": {"meat": 90, "veg": 60}, "how": "ホイルに鮭ときのことバターを包み、ふたをしたフライパンで12分ほど焼く"},
    {"id": "cabbage_omelet", "name": "キャベツの卵とじ丼", "minutes": 10, "items": ["キャベツ", "卵"],
     "need": {"veg": 80, "other": 100}, "how": "めんつゆで刻んだキャベツを煮て、溶き卵でとじ、ご飯にのせる"},
    {"id": "keema", "name": "ひき肉と玉ねぎの即席カレー", "minutes": 15, "items": ["ひき肉", "玉ねぎ"],
     "need": {"meat": 100, "veg": 80}, "how": "みじん切りの玉ねぎとひき肉を炒め、水少しとカレールウを1かけ入れて煮つめる"},
    {"id": "ginger_pork", "name": "豚肉と玉ねぎのしょうが焼き", "minutes": 15, "items": ["豚肉", "玉ねぎ"],
     "need": {"meat": 120, "veg": 70}, "how": "玉ねぎと豚肉を炒め、しょうが・しょうゆ・みりんをからめる"},
    {"id": "tofu_salad", "name": "豆腐のっけサラダ丼", "minutes": 10, "items": ["豆腐", "レタスなど"],
     "need": {"other": 150, "veg": 60}, "how": "ご飯に水を切った豆腐・ちぎった野菜・かつお節をのせ、しょうゆとごま油をかける"},
    {"id": "milk_soup", "name": "ベーコンと野菜のミルクスープパスタ", "minutes": 18, "items": ["ベーコン", "青菜", "牛乳"],
     "need": {"meat": 40, "veg": 70, "other": 150}, "how": "鍋でベーコンと野菜を炒め、水とパスタをゆで、最後に牛乳を入れて温める"},
]
BY_ID = {r["id"]: r for r in RECIPES}


def pick(stock: dict, soon: dict, recent, max_min: int):
    """冷蔵庫の在庫（見えている量）から、作れるもの1〜2品と、1種類だけ買い足せば作れるもの1品を選ぶ。
    早く使いたい食材を多く使うもの → 早く作れるもの、の順。最近作ったものは後ろに回す。"""
    ready, buy = [], []
    for r in RECIPES:
        if r["minutes"] > max_min:
            continue
        miss = [c for c, g in r["need"].items() if stock.get(c, 0) < 0.8 * g]
        uses = sum(min(g, soon.get(c, 0)) for c, g in r["need"].items())
        key = (r["id"] in recent, -uses, r["minutes"], r["id"])
        if not miss:
            ready.append((key, r))
        elif len(miss) == 1:
            buy.append((key, r, miss[0]))
    ready.sort(key=lambda x: x[0])
    buy.sort(key=lambda x: x[0])
    return [r for _, r in ready[:2]], [(r, c) for _, r, c in buy[:1]]

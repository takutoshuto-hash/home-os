"""気象庁の発表を、家の式に渡す値に直す（決まりは、全部このファイルにある）。

出どころ: 気象庁防災情報XML（公式の機械向け配信。登録なし・無料）の「府県天気予報（Ｒ１）」VPFD51、東京都の中の 東京地方（130010）
  https://xml.kishou.go.jp/xmlpull.html
  - 5時・11時・17時の1日3回の発表。天気の文、6時間ごとの雨の確率、3時間ごとの天気（晴れ・くもり・雨…）が入っている。
  - 見出しの一覧（フィード）には過去1週間の発表も残る。だから、止まっていた家が追いつくときも「その時刻に出ていた発表」を使える。
  - 取るのは、新しい発表が出ているはずなのに手元にないときだけ。取れないときは5分（1時間を過ぎたら30分）あけて取り直し、それまでは前の発表のまま。

家の式に渡す値の決まり  [推測]
  | 家の式の値 | 決まり |
  | 雨の確率（1時間ごと） | 3時間ごとの天気が「雨」「雪」の時間は、気象庁の6時間の確率をそのまま。ほかの時間は、その半分（最大 49%） |
  | 発電（雲の量）       | 3時間ごとの天気で3段階: 晴れ 0.09、くもり 0.84、雨・雪 1.0 |
  | 雨の量               | 作らない（家の式は、降るか降らないかしか使わない） |
  半分の根拠: 2024年の東京の観測で、6時間に1mm以上降った枠のうち、雨が主でない時間の前後1時間に雨があったのは 52%（2025年は 56%）。
  3段階の根拠: 2024年の観測で、3時間の日照が半分以上なら晴れ、3時間のうち2時間以上が雨（0.5mm以上）なら雨、ほかはくもり、と分けたときの平均。
              2025年の観測で確かめると、1日の発電は平均 16.1kWh に対し 15.7kWh、1日ごとの誤差は平均 2.2kWh（天気の区分が全部当たったとして）。
  49%で止める理由: 家は50%以上で「雨の予報」とみなす。気象庁が「雨」と言っていない時間を、こちらの計算だけで雨の予報にしない。

画面に出してよいもの
  上の値は、家の段取りを計算する中だけで使う。画面や家族への一言に出すのは、気象庁の発表そのもの（fc["jma"] の文・確率・時刻）だけ。
  こちらで作った時刻ごとの確率や発電の見込みを「天気予報」として見せない（気象庁の留意事項: 電文の内容と違う予報の値を
  表示することは予報業務にあたり、気象業務法17条の許可がないと認められない。https://xml.kishou.go.jp/considerationforxml.pdf）。
"""
from __future__ import annotations

import datetime as dt
import re
import time
import xml.etree.ElementTree as ET

from .fetch_weather import get

SOURCE_JA = "出典：気象庁ホームページ（https://www.jma.go.jp/）、気象庁防災情報XML（https://xml.kishou.go.jp/）を加工して作成"
FEED = "https://www.data.jma.go.jp/developer/xml/feed/{}.xml"          # regular=直近、regular_l=過去1週間（1時間ごとに更新）
AREA, FILE = "130010", re.compile(r"<id>(https://www\.data\.jma\.go\.jp/developer/xml/data/(\d{14})_\d+_VPFD51_130000\.xml)</id>")
ISSUES = (5, 11, 17)
OTHER_X, OTHER_MAX = 0.5, 0.49
CLOUD = {"晴": 0.09, "く": 0.84, "雨": 1.0, "雪": 1.0}
NS = {"b": "http://xml.kishou.go.jp/jmaxml1/body/meteorology1/", "i": "http://xml.kishou.go.jp/jmaxml1/informationBasis1/",
      "e": "http://xml.kishou.go.jp/jmaxml1/elementBasis1/", "c": "http://xml.kishou.go.jp/jmaxml1/"}


def _t(s) -> dt.datetime:
    return dt.datetime.fromisoformat(s).replace(tzinfo=None)


def wet(w: str) -> bool:
    return "雨" in w or "雪" in w


def parse(xml: str) -> dict:
    """1回の発表 → {"issued": 発表の時刻, "text": {日付: 天気の文}, "pop": {時刻: 6時間の確率%}, "wx": {時刻: 3時間の天気}}。"""
    r = ET.fromstring(xml.encode("utf-8"))
    if r.findtext(".//c:Status", namespaces=NS) != "通常":
        raise ValueError("訓練・試験の電文")
    out = {"issued": _t(r.findtext(".//i:ReportDateTime", namespaces=NS)), "text": {}, "pop": {}, "wx": {}}
    for ts in r.iterfind(".//b:TimeSeriesInfo", NS):
        at = {x.get("timeId"): _t(x.findtext("b:DateTime", namespaces=NS)) for x in ts.iterfind("b:TimeDefines/b:TimeDefine", NS)}
        for it in ts.iterfind("b:Item", NS):
            if it.findtext("b:Area/b:Code", namespaces=NS) != AREA:
                continue
            for p in it.iterfind(".//b:Property", NS):
                kind = p.findtext("b:Type", namespaces=NS)
                if kind == "天気":
                    for x in p.iterfind(".//b:WeatherForecastPart", NS):
                        out["text"][at[x.get("refID")].date()] = x.findtext("b:Sentence", namespaces=NS).replace("\u3000", " ")
                elif kind == "降水確率":
                    for x in p.iterfind(".//e:ProbabilityOfPrecipitation", NS):
                        if x.text:
                            out["pop"][at[x.get("refID")]] = int(x.text)
                elif kind == "３時間内卓越天気":
                    for x in p.iterfind(".//e:Weather", NS):
                        if x.text:
                            out["wx"][at[x.get("refID")]] = x.text
    if not (out["text"] and out["pop"] and out["wx"]):
        raise ValueError("東京地方の予報が入っていない")
    return out


def to_fc(date: dt.date, issues: list[dict]) -> dict | None:
    """その日の家の式の値。issues は見えている発表（古い順）。新しい発表に入っていない時間（もう過ぎた時間）は、前の発表で埋める。"""
    last = issues[-1]
    day = dt.datetime.combine(date, dt.time())
    pop, wx = [None] * 24, [None] * 24
    for x in issues:
        for h in range(24):
            t = day + dt.timedelta(hours=h)
            pop[h] = x["pop"].get(t.replace(hour=h // 6 * 6), pop[h])
            wx[h] = x["wx"].get(t.replace(hour=h // 3 * 3), wx[h])
    if pop[23] is None or wx[23] is None:
        return None
    for h in range(22, -1, -1):                     # どの発表にもない早い時間は、次の時間と同じとみなす
        pop[h] = pop[h + 1] if pop[h] is None else pop[h]
        wx[h] = wx[h + 1] if wx[h] is None else wx[h]
    hours = lambda d, n: [[t.hour, t.hour + n, v] for t, v in sorted(d.items()) if t.date() == date]        # noqa: E731
    return {"rain_p": [round(p / 100 if wet(w) else min(OTHER_MAX, p / 100 * OTHER_X), 3) for p, w in zip(pop, wx)],
            "cloud": [CLOUD["雨" if wet(w) else w[0]] if wet(w) or w[0] in CLOUD else CLOUD["く"] for w in wx],
            "jma": {"issued": last["issued"].isoformat(timespec="minutes"), "text": last["text"].get(date, ""),
                    "pop": hours(last["pop"], 6), "wx": hours(last["wx"], 3)}}


def due_issue(at: dt.datetime) -> dt.datetime:
    """at までに出ているはずの、いちばん新しい発表の時刻。"""
    hs = [h for h in ISSUES if h <= at.hour]
    return dt.datetime.combine(at.date() - dt.timedelta(days=not hs), dt.time(hs[-1] if hs else ISSUES[-1]))


class JmaForecasts:
    """発表をためておき、「その時刻に見えていた発表」を返す。"""

    def __init__(self, get=get, clock=time.time):
        self.get, self.clock = get, clock
        self.issues = {}                            # 電文の番地 → 中身
        self.next_try, self.fails = 0.0, 0
        self.long_at = None                         # 過去1週間の一覧を最後に見た時刻

    def __getstate__(self):                         # 家と一緒に保存する（関数は保存しない）
        return {**self.__dict__, "get": None, "clock": None}

    def __setstate__(self, s):
        self.__dict__.update({**s, "get": get, "clock": time.time, "next_try": 0.0})

    def _seen(self, at):
        return sorted((x for x in self.issues.values() if x["issued"] <= at and x["got"] <= at), key=lambda x: (x["issued"], x["got"]))

    def _load(self, feed, at):
        oldest = due_issue(at - dt.timedelta(days=1)) - dt.timedelta(hours=12)
        for url, stamp in FILE.findall(self.get(FEED.format(feed))):
            got = dt.datetime.strptime(stamp, "%Y%m%d%H%M%S") + dt.timedelta(hours=9)         # 電文が出た時刻（番地の中の世界標準時）
            if url not in self.issues and got >= oldest:
                try:
                    self.issues[url] = {**parse(self.get(url)), "got": got}
                except (ValueError, ET.ParseError) as e:              # 読めない電文は飛ばす（前の発表が残る）
                    print("読めない電文:", url.rsplit("/", 1)[-1], e, flush=True)
        for url in [u for u, x in self.issues.items() if x["got"] < oldest]:
            del self.issues[url]

    def at(self, at: dt.datetime) -> list[dict]:
        """at に見えていた発表（古い順）。出ているはずの発表が手元になければ、取りに行く。1つもなければ例外。"""
        seen = self._seen(at)
        if (not seen or seen[-1]["issued"] < due_issue(at)) and self.clock() >= self.next_try:
            try:
                if seen:
                    self._load("regular", at)
                seen = self._seen(at)
                if (not seen or seen[-1]["issued"] < due_issue(at)) and (self.long_at is None or self.clock() - self.long_at > 3600 or not seen):
                    self._load("regular_l", at)
                    self.long_at = self.clock()
            except Exception as e:                  # つながらないときは、手元にある発表で続ける
                print("気象庁の発表が取れない:", type(e).__name__, flush=True)
            seen = self._seen(at)
            ok = bool(seen) and seen[-1]["issued"] >= due_issue(at)
            self.fails = 0 if ok else self.fails + 1
            self.next_try = 0.0 if ok else self.clock() + (290 if self.fails < 12 else 1790)
        if not seen:
            raise RuntimeError("気象庁の発表がまだ1つも取れていない")
        return seen

    def days(self, at: dt.datetime) -> dict:
        """{日付: 家の式の値}。at に見えていた発表だけで作る。"""
        seen = self.at(at)
        out = {at.date() + dt.timedelta(days=i): to_fc(at.date() + dt.timedelta(days=i), seen) for i in (0, 1)}
        return {d: v for d, v in out.items() if v}


def main():
    """今の発表と、家の式に渡す値を見るだけ。"""
    from .live_weather import now
    for d, v in JmaForecasts().days(now()).items():
        print(d, v["jma"])
        print("  家の式: 雨", v["rain_p"], "雲", v["cloud"])
    print(SOURCE_JA)


if __name__ == "__main__":
    main()

"""住所を位置に変える（デジタル庁 アドレス・ベース・レジストリ、CC BY 4.0）。

番地まで合ったものだけを返す：
  住居表示の地域 → 街区（「3番20号」の 3）の代表点
  それ以外       → 地番（「595-2」）の代表点
町名までしか合わないものは位置がずれるので返さない（推測で置かない）。
"""
import csv, io, os, re, unicodedata, urllib.request, zipfile

BASE = "https://data.address-br.digital.go.jp"
UA = {"User-Agent": "hitoppuro-data-build/0.1"}
KANJI_NUM = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def _csv(cache, kind, scope, code):
    path = os.path.join(cache, "abr", f"{kind}_{scope}{code}.csv.zip")
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        b = urllib.request.urlopen(urllib.request.Request(f"{BASE}/{kind}/{scope}/{kind}_{scope}{code}.csv.zip", headers=UA), timeout=200).read()
        open(path, "wb").write(b)
    with zipfile.ZipFile(path) as z:
        return list(csv.DictReader(io.StringIO(z.read(z.namelist()[0]).decode("utf-8-sig"))))


def _nfkc(s):
    return unicodedata.normalize("NFKC", s).replace(" ", "").replace("ー", "-").replace("−", "-").replace("－", "-")


def _kanji_int(s):
    if s.isdigit(): return int(s)
    if s == "十": return 10
    if s.startswith("十"): return 10 + KANJI_NUM[s[1]]
    if s.endswith("十"): return KANJI_NUM[s[0]] * 10
    if "十" in s: return KANJI_NUM[s[0]] * 10 + KANJI_NUM[s[2]]
    return KANJI_NUM.get(s)


class Geocoder:
    def __init__(self, cache, pref):
        self.cache = cache
        self.cities = {r["city"] + r["ward"]: r["lg_code"] for r in _csv(cache, "mt_city", "pref", f"{pref:02d}")}
        self.loaded = {}

    def _city(self, lg):
        if lg in self.loaded: return self.loaded[lg]
        towns = _csv(self.cache, "mt_town", "city", lg)
        blk = {(r["machiaza_id"], r["blk_id"]): (float(r["rep_lat"]), float(r["rep_lon"])) for r in _csv(self.cache, "mt_rsdtdsp_blk_pos", "city", lg)}
        prc = {(r["machiaza_id"], r["prc_id"]): (float(r["rep_lat"]), float(r["rep_lon"])) for r in _csv(self.cache, "mt_parcel_pos", "city", lg)}
        # 長い町名から先に当てる（「森町」より先に「森」に当たらないように）
        # 丁目・小字があるもの（細かい町字）から先に試す
        towns.sort(key=lambda r: (-len(r["oaza_cho"].removeprefix("大字")), not r["chome_number"], not r["koaza"]))
        self.loaded[lg] = (towns, blk, prc)
        return self.loaded[lg]

    def lookup(self, address):
        """(lat, lon, 精度) を返す。番地まで合わなければ None"""
        a = _nfkc(address)
        lg = next((c for name, c in sorted(self.cities.items(), key=lambda x: -len(x[0])) if a.startswith(_nfkc(name))), None)
        if not lg: return None
        city_name = next(n for n, c in self.cities.items() if c == lg)
        rest = a[len(_nfkc(city_name)):]
        towns, blk, prc = self._city(lg)
        for t in towns:
            oaza = _nfkc(t["oaza_cho"])
            names = [oaza] + ([oaza[2:]] if oaza.startswith("大字") else [])
            hit = next((n for n in names if rest.startswith(n)), None)
            if not hit: continue
            r = rest[len(hit):]
            if t["chome_number"]:
                m = re.match(r"([0-9]+|[一二三四五六七八九十]+)丁目", r)
                if not m or _kanji_int(m.group(1)) != int(t["chome_number"]): continue
                r = r[m.end():]
            if t["koaza"]:
                k = _nfkc(t["koaza"])
                if not (r.startswith("字" + k) or r.startswith(k)): continue
            r = re.sub(r"^字[^0-9]+", "", r)  # 「字六反田」など、町字マスターにない小字は読み飛ばす
            nums = re.findall(r"[0-9]+", r)
            if not nums: continue
            if t["rsdt_addr_flg"] == "1":
                p = blk.get((t["machiaza_id"], f"{int(nums[0]):03d}"))
                if p: return p[0], p[1], "街区"
            else:
                n1 = int(nums[0]); n2 = int(nums[1]) if len(nums) > 1 else 0
                p = prc.get((t["machiaza_id"], f"{n1:05d}{n2:05d}00000")) or prc.get((t["machiaza_id"], f"{n1:05d}0000000000"))
                if p: return p[0], p[1], "地番"
            # 合わなければ、ほかの町字（「大字生石」と「生石四丁目」など）も試す
        return None

#!/usr/bin/env python3
"""ひとっぷろの温泉データを作る。

使い方（Hitoppuro/ で）:
  python3 tools/data/build_onsen.py --pref 44            # 大分県（標準ライブラリだけで動く）
  python3 tools/data/build_onsen.py --pref 44 --refresh  # 取り直す

出どころ（ライセンスは DATA_SOURCES.md）:
  - OpenStreetMap（ODbL）          入浴施設の名前と位置
  - Wikidata（CC0）                 温泉地（Q655311 温泉 の項目）
  - 国土数値情報 行政区域 N03（CC BY 4.0）  都道府県・市町村
  - 大分市 公衆浴場許可施設一覧（CC BY 2.1 JP）  照らし合わせと、OSM にない入浴施設の追加
  - アドレス・ベース・レジストリ（CC BY 4.0）  許可一覧の住所を位置に変える（番地まで合うものだけ）
MapKit など地図サービスの検索結果は、保存が禁止されているので使わない。
推測で埋めない：取れなかった項目は null のまま。
"""
from abr import Geocoder
import argparse, csv, datetime, io, json, math, os, re, sys, time, unicodedata, urllib.parse, urllib.request, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "cache")
OUT = os.environ.get("ONSEN_OUT") or os.path.join(HERE, "..", "data")
UA = {"User-Agent": "hitoppuro-data-build/0.1"}
TODAY = datetime.date.today().isoformat()

PREF_ISO = {44: "JP-44"}
N03_URL = "https://nlftp.mlit.go.jp/ksj/gml/data/N03/N03-2026/N03-20260101_{:02d}_GML.zip"
# 公衆浴場許可の一覧を CC BY で出している自治体（見つけたら足す）
PERMIT_CSV = {44: [("大分市", "https://www.city.oita.oita.jp/o095/documents/20260331kouyoku.csv", "CC BY 2.1 JP")]}


def fetch(url, path, data=None, refresh=False):
    if os.path.exists(path) and not refresh:
        return open(path, "rb").read()
    for i in range(4):
        try:
            req = urllib.request.Request(url, data=data, headers=UA)
            b = urllib.request.urlopen(req, timeout=200).read()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            open(path, "wb").write(b)
            return b
        except Exception as e:
            print("  retry", url[:80], e, file=sys.stderr)
            time.sleep(5 * (i + 1))
    raise SystemExit("取得できませんでした: " + url)


def norm(s):
    s = unicodedata.normalize("NFKC", s or "")
    s = re.sub(r"[\s・･()（）「」『』〈〉\-ー－~〜;:：]", "", s)
    return s.replace("溫", "温")


def dist(a, b):
    dl = math.radians(b[0] - a[0]); dn = math.radians(b[1] - a[1])
    h = math.sin(dl / 2) ** 2 + math.cos(math.radians(a[0])) * math.cos(math.radians(b[0])) * math.sin(dn / 2) ** 2
    return 12742000 * math.asin(math.sqrt(h))


# ---------- 行政区域 ----------
class Admin:
    def __init__(self, pref, refresh):
        z = fetch(N03_URL.format(pref), os.path.join(CACHE, f"n03_{pref:02d}.zip"), refresh=refresh)
        with zipfile.ZipFile(io.BytesIO(z)) as zf:
            g = json.loads(zf.read(next(n for n in zf.namelist() if n.endswith(".geojson"))))
        self.polys = []
        for f in g["features"]:
            p = f["properties"]
            city = "".join(x for x in (p["N03_003"], p["N03_004"]) if x and not x.endswith("郡")) if p["N03_004"] else None
            if p["N03_003"] and p["N03_003"].endswith("郡"):
                city = p["N03_003"] + (p["N03_004"] or "")
            geom = f["geometry"]
            rings = [geom["coordinates"][0]] if geom["type"] == "Polygon" else [c[0] for c in geom["coordinates"]]
            for r in rings:
                xs = [c[0] for c in r]; ys = [c[1] for c in r]
                self.polys.append((min(xs), min(ys), max(xs), max(ys), r, p["N03_001"], city))

    def lookup(self, lat, lon):
        for x0, y0, x1, y1, r, pref, city in self.polys:
            if x0 <= lon <= x1 and y0 <= lat <= y1 and inside(lon, lat, r):
                return pref, city
        return None, None


def inside(x, y, ring):
    c = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i][0], ring[i][1]; xj, yj = ring[j][0], ring[j][1]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            c = not c
        j = i
    return c


# ---------- OpenStreetMap ----------
EXCLUDE_NAME = re.compile(r"足湯|手湯|足蒸|足むし|マッサージ|エステ|整体|サウナ$|プール")


def osm(pref, refresh):
    q = f"""[out:json][timeout:300];
area["ISO3166-2"="{PREF_ISO[pref]}"]->.a;
( nwr["amenity"="public_bath"](area.a); nwr["bath:type"](area.a); );
out center tags;"""
    b = fetch("https://overpass-api.de/api/interpreter", os.path.join(CACHE, f"osm_{pref:02d}.json"),
              data=urllib.parse.urlencode({"data": q}).encode(), refresh=refresh)
    out, dropped = [], []
    for e in json.loads(b)["elements"]:
        t = e.get("tags", {})
        lat = e.get("lat") or e.get("center", {}).get("lat"); lon = e.get("lon") or e.get("center", {}).get("lon")
        raw = t.get("name") or t.get("name:ja")
        why = None
        if not raw: why = "名前なし"
        elif t.get("bath:type") in ("foot_bath", "hand_bath"): why = "足湯・手湯"
        elif EXCLUDE_NAME.search(raw): why = "足湯・マッサージなど"
        elif t.get("tourism") == "hotel" and t.get("fee") == "no": why = "宿の宿泊者専用"
        elif t.get("access") in ("private", "customers") : why = "利用者限定"
        if why:
            dropped.append({"name": raw, "why": why, "osm": f"{e['type']}/{e['id']}"}); continue
        # 「長湯温泉;ながの湯」のように ; で区切られた名前はつなげて1つにする
        parts = [p.strip() for p in raw.split(";") if p.strip()]
        name = re.sub(r"（座標誤差あり）", "", " ".join(parts))
        out.append({
            "name": name, "lat": round(lat, 6), "lon": round(lon, 6),
            "kind": kind_of(name, t),
            "dayUse": None,  # OSM の fee は料金の有無で、日帰りできるかどうかではない
            "fee": None, "hours": t.get("opening_hours"), "website": t.get("website") or t.get("contact:website"),
            "sources": [{"id": "osm", "ref": f"{e['type']}/{e['id']}"}],
            "note": "座標誤差あり（OSM の名前に記載）" if "座標誤差あり" in raw else None,
        })
    return out, dropped


def kind_of(name, t):
    if re.search(r"スーパー銭湯|健康ランド|スパ|SPA", name): return "スーパー銭湯・スパ"
    if re.search(r"家族風呂|家族湯", name): return "家族湯"
    if re.search(r"共同浴場|共同湯|共同温泉", name): return "共同湯"
    if re.search(r"銭湯", name): return "銭湯"
    return "入浴施設"


# ---------- Wikidata（温泉地） ----------
WD_QUERY = """SELECT ?item ?label ?coord ?site WHERE {
  ?item wdt:P31/wdt:P279* wd:Q655311 ; wdt:P17 wd:Q17 ; wdt:P625 ?coord .
  ?item rdfs:label ?label FILTER(lang(?label)="ja")
  OPTIONAL { ?item wdt:P856 ?site }
}"""


def wikidata_onsen(admin, refresh):
    """Q655311（温泉）とその下位分類の日本の項目。全国分を1回だけ取ってキャッシュする"""
    b = fetch("https://query.wikidata.org/sparql?" + urllib.parse.urlencode({"query": WD_QUERY, "format": "json"}),
              os.path.join(CACHE, "wikidata_onsen_jp.json"), refresh=refresh)
    out = {}
    for x in json.loads(b)["results"]["bindings"]:
        name = x["label"]["value"]
        # 地獄（見る温泉）や道の駅などは除き、名前に温泉・湯・鉱泉がつくものだけ
        if not re.search(r"温泉|湯|鉱泉", name) or "地獄" in name and "温泉" not in name: continue
        m = re.match(r"Point\(([-\d.]+) ([-\d.]+)\)", x["coord"]["value"])
        if not m: continue
        lon, lat = float(m.group(1)), float(m.group(2))
        pr, city = admin.lookup(lat, lon)
        if not pr: continue
        qid = x["item"]["value"].rsplit("/", 1)[1]
        name = re.sub(r"（.*?）$", "", name)  # 「国見温泉（大分県）」→「国見温泉」
        out[qid] = {"name": name, "pref": pr, "city": city, "lat": round(lat, 6), "lon": round(lon, 6), "kind": "温泉地",
                    "dayUse": None, "fee": None, "hours": None, "website": x.get("site", {}).get("value"), "note": None,
                    "sources": [{"id": "wikidata", "ref": qid}]}
    return list(out.values())


# ---------- 公衆浴場の許可一覧（照らし合わせ） ----------
def permits(pref, refresh):
    rows = []
    for city, url, lic in PERMIT_CSV.get(pref, []):
        b = fetch(url, os.path.join(CACHE, "permit_" + os.path.basename(url)), refresh=refresh)
        for enc in ("utf-8-sig", "cp932"):
            try: text = b.decode(enc); break
            except UnicodeDecodeError: continue
        for r in csv.DictReader(io.StringIO(text)):
            # 営業者（個人名のことがある）は持たない
            rows.append({"name": r["施設名称"].strip(), "address": r["施設所在地"].strip(), "type": r.get("種別"), "city": city})
    return rows


def merge(items):
    """同じ名前で 300m 以内、または 40m 以内で名前の片方がもう片方を含むものは1件にまとめる"""
    out = []
    for it in items:
        k = norm(it["name"])
        hit = None
        for o in out:
            ok = norm(o["name"]); d = dist((it["lat"], it["lon"]), (o["lat"], o["lon"]))
            if (k == ok and d < 300) or (d < 40 and (k in ok or ok in k)):
                hit = o; break
        if hit:
            for key in ("hours", "website", "note"):
                hit[key] = hit[key] or it[key]
            hit["sources"] += [s for s in it["sources"] if s not in hit["sources"]]
            if len(it["name"]) > len(hit["name"]): hit["name"] = it["name"]
        else:
            out.append(dict(it))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pref", type=int, nargs="+", default=[44])
    ap.add_argument("--refresh", action="store_true")
    a = ap.parse_args()
    os.makedirs(OUT, exist_ok=True)
    report = {}
    for pref in a.pref:
        admin = Admin(pref, a.refresh)
        fac, dropped = osm(pref, a.refresh)
        fac = merge(fac)
        for f in fac:
            f["pref"], f["city"] = admin.lookup(f["lat"], f["lon"])
        fac = [f for f in fac if f["pref"]]
        # Wikidata の項目が OSM の施設と同じもの（竹瓦温泉など）なら、施設のほうにまとめる
        areas = []
        for w in wikidata_onsen(admin, a.refresh):
            k = norm(w["name"])
            same = [f for f in fac if norm(f["name"]).startswith(k) and dist((f["lat"], f["lon"]), (w["lat"], w["lon"])) < 400]
            if same:
                for f in same: f["sources"].append(w["sources"][0]); f["website"] = f["website"] or w["website"]
            else:
                areas.append(w)
        # 許可一覧：名前で OSM と照らし合わせ、OSM にないものは住所から位置を出して足す
        pm = permits(pref, a.refresh)
        geo = Geocoder(CACHE, pref)
        unmatched, added, not_bath = [], [], []
        seen = set()
        for p in pm:
            pname = re.sub(r"（.*?）|\s+$", "", p["name"]).strip()
            k = norm(pname)
            src = {"id": "permit_oita_city", "ref": p["name"]}
            # 「天然温泉」のような一般的な名前だけでは照らし合わせない
            generic = k in ("天然温泉", "温泉", "銭湯") or len(k) < 3
            m = [] if generic else [f for f in fac if f["city"] == p["city"] and (k in norm(f["name"]) or norm(f["name"]) in k)]
            pos = geo.lookup(p["address"])
            if not m and pos:
                m = [f for f in fac if dist((f["lat"], f["lon"]), pos[:2]) < 150]
            if m:
                for f in m:
                    if src not in f["sources"]: f["sources"].append(src)
                continue
            # 許可一覧にはサウナ・ゴルフ場・スポーツクラブ・介護施設なども入っている。名前に温泉・湯・銭湯・スパがあるものだけ足す
            if not re.search(r"温泉|湯|銭湯|スパ", pname):
                not_bath.append(p); continue
            if not pos:
                unmatched.append(p); continue
            if (pname, pos[:2]) in seen: continue
            seen.add((pname, pos[:2]))
            pr, city = admin.lookup(pos[0], pos[1])
            added.append({"name": unicodedata.normalize("NFKC", pname).replace("  ", " "), "lat": round(pos[0], 6), "lon": round(pos[1], 6),
                          "kind": "銭湯" if p["type"] == "一般" else "入浴施設",  # 種別「一般」は一般公衆浴場（いわゆる銭湯）
                          "pref": pr, "city": city, "dayUse": None, "fee": None, "hours": None, "website": None,
                          "note": f"位置は住所（{pos[2]}）の代表点",
                          "sources": [src, {"id": "abr", "ref": pos[2]}]})
        fac += added
        spots = []
        for i, f in enumerate(sorted(fac + areas, key=lambda f: (f["city"] or "", f["kind"] != "温泉地", f["name"]))):
            f["id"] = f"{pref:02d}-{i + 1:05d}"
            f["checked"] = TODAY
            spots.append({k: f.get(k) for k in ("id", "name", "kind", "lat", "lon", "pref", "city", "dayUse", "fee", "hours", "website", "note", "sources", "checked")})
        json.dump({"version": TODAY, "spots": spots}, open(os.path.join(OUT, f"onsen_{pref:02d}.json"), "w"), ensure_ascii=False, separators=(",", ":"))
        json.dump({"dropped": dropped, "permit_added": added, "permit_no_position": unmatched, "permit_not_bath": not_bath}, open(os.path.join(HERE, f"review_{pref:02d}.json"), "w"), ensure_ascii=False, indent=1)
        report[pref] = {"施設": len(fac), "温泉地": len(areas), "除外": len(dropped), "許可一覧": len(pm), "許可一覧で照合できた施設": sum(1 for f in fac if any(s["id"].startswith("permit") for s in f["sources"])), "許可一覧から追加": len(added), "許可一覧で位置が出せない": len(unmatched), "許可一覧で入浴施設でないもの": len(not_bath)}
    print(json.dumps(report, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()

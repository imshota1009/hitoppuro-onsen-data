# hitoppuro-onsen-data

湯めぐりアプリ「ひとっぷろ」で使う、日本の温泉地・入浴施設のデータです。今は大分県（`data/onsen_44.json`）だけです。

- ライセンス: ODbL 1.0（LICENSE.md）。OpenStreetMap（© OpenStreetMap contributors）を含みます
- 出どころと出典: tools/DATA_SOURCES.md
- 作り直し: `python3 tools/build_onsen.py --pref 44`（Python 3.9 以上、標準ライブラリだけ）

## 1件の形
| 項目 | 内容 |
|---|---|
| id, name, kind | 温泉地 / 入浴施設 / 銭湯 / 共同湯 / 家族湯 / スーパー銭湯・スパ |
| lat, lon, pref, city | 位置と都道府県・市町村 |
| dayUse, fee, hours, website | わかるものだけ。確かめられない項目は null |
| note | 位置が住所の代表点のときなどの注意 |
| sources | 出どころ（osm / wikidata / permit_oita_city / abr） |
| checked | データを作った日 |

足りない施設は tools/osm_todo_44.md にまとめています。直すときは OpenStreetMap に登録してください。

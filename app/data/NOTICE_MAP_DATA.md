# Map data: provenance, attribution and licences

Built by `tools/build_map_data.py`; identical inputs give byte-identical files. **No name, coordinate or road in
these files was typed in, estimated or edited by this project.**

| File | Content | Source | Licence / terms |
|---|---|---|---|
| `ua_label_settlements.tsv.gz` | 29k cities, towns and villages: Ukrainian name, category, centre point | The server's `server/parser/data/ua_settlements.tsv.gz` (see its NOTICE.md): names from **KATOTTG**, the state register (Ministry of Development of Communities and Territories of Ukraine); centre points © **OpenStreetMap contributors** via `alexbabintsev/ua-geo` v0.1.0 | Register: public official data. Coordinates: **ODbL 1.0** (https://www.openstreetmap.org/copyright) |
| `ua_main_roads.json.gz` | Main roads (highways) only, clipped to Ukraine and simplified to ~1 km | **Natural Earth** 1:10m roads (`ne_10m_roads`) | Public domain; no attribution required |
| `ukraine_cities.py` rank | Project's own curated list of frequently named places, used only to order label priority | This project | - |

Required attribution when the settlement labels are shown: **© OpenStreetMap contributors (ODbL) · KATOTTG.**
The map shows a short "© OpenStreetMap" next to the (i) credits button in the "Карта" and "Супутник" modes; the full text and
licence links (ODbL, KATOTTG, Natural Earth, EOX/CC BY 4.0) open from that button. In "Супутник" the EOX imagery credit
stays on screen at all times, as its terms ask.

## Modifications to the upstream data
1. Settlement level 4 and the two special-status cities (Київ, Севастополь) kept; only rows with coordinates.
2. 74 settlement rows whose coordinates are identical to another place's are dropped (same rule as the server: the
   upstream matching gave one OSM object to several same-named villages, so none can be trusted). The 58 register
   rows that have no coordinates at all are not included.
3. Where a curated place matches a register settlement (same name, within 25 km) the curated coordinates are used, as
   the server does ("curated pins win"). Curated places with no match are kept with their curated coordinates.
4. Roads: only the road classes drawn, clipped to the outlines of the 27 oblasts used by the app, simplified.

## Limits (be honest about what this is)
* **Roads are main highways only**, generalised (Natural Earth 1:10m). Local and village roads are not included. A full
  road network would need an OpenStreetMap extract (ODbL) or vector tiles, which are not bundled.
* **No population data**, so label priority is category (city, town, village) plus the curated list.
* The ODbL is a share-alike database licence. If you redistribute the settlement file outside this application, read
  the ODbL terms and keep this notice with it. This is provenance information, not legal advice.

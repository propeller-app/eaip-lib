# VFR database and other non-eAIP sources — review

Date: 2026-12-01. Review only: no library code changed, nothing committed.
Reviewer: OpenCode session; all downloaded data is in `tmp/vfr-review/` (gitignored).

## 1. Why

The CAA 1:500,000 VFR chart shows features that the UK AIP does not publish:
unlicensed aerodromes, military and foreign aerosites, disused aerodromes,
obstacles and VRPs. MATZ is published in eAIP ENR 2.2, so this review only
needed non-eAIP sources for the other features. `caa-map` has data for licensed
ADs and airspace but not for these. This review looked for non-eAIP sources,
downloaded and profiled them, and proposes how to extract them.

**Recommendation:** use the NATS VFR database **CSV** as the source of truth
(the KML is a derived, slightly stale visualisation). It adds 446 active
aerodrome/helicopter sites and 188 disused sites that are on the chart and not
in the civil AIP, plus 35 military navaids. The VFR obstacle list and the VRP
list are useful follow-ons. MATZ is not in this dataset, but it is published in
the eAIP at ENR 2.2 paragraph 2.4 and is exported from there by E60.

## 2. Sources reviewed

All links are from the Resources page
<https://nats-uk.ead-it.com/cms-nats/opencms/en/Charts/vfr-charts/Resources/>
and the Digital Datasets page
<https://nats-uk.ead-it.com/cms-nats/opencms/en/Publications/digital-datasets/>.

| Source | File (as downloaded) | Dataset date | Size | Format |
|---|---|---|---|---|
| VFR database (CSV) | `VFR-Database-Unlicensed-Military-and-Foreign-Aerosites-29-Oct-2026.csv` | 29 Oct 2026 | 96 KB | CSV, 70 columns |
| VFR database (map) | `VFR-Database-29-Oct-2026.KML` | 29 Oct 2026 | 2.6 MB | KML 2.2 XML (despite "KMZ/KML" label) |
| VFR obstacles | `VFR_Obstacles_2026_11_26_XLS.zip` → `.xls` + `.sha256` | 26 Nov 2026 (AIRAC) | 2.4 MB | BIFF8 XLS, 6 sheets |
| VRP list | `EG_VRP_DS_AREA1_FULL_20260903_CSV.zip` → csv + metadata | 03 Sep 2026 | 28 KB | CSV, 6 columns |
| VFR update form | `VFR-Database-Unlicensed-and-Foreign-Aerosites-Form.xls` | 2019 | 141 KB | XLS template, not data |
| Frequency reference cards | `*_AIRAC08-26_whole.pdf` etc. | AIRAC 08/12-26 | not downloaded | PDF, 6 cards |

The DATASET page also lists the parent datasets and the candidates for other
gaps (see section 7): UK ICAO AIP Dataset (XML/KML), LAC/PC Sector Dataset
(XML/KML), SSR Code List (XLSX) and the UK ICAO Obstacle Dataset Area 1.

## 3. VFR database CSV — the main find

### 3.1 Shape

`773` physical rows = `4` region headers + `671` data rows + `98` fully blank
rows. Ignore anything without an ARP coordinate. The 4 headers are
`ENGLAND (including Isles of Man and Wight)`, `Wales`,
`Scotland (Including Hebrides, Orkney & Shetland)`, `Northern Ireland`; they
only group the file and carry no data.

Columns are 70. The useful ones:

| Column | Notes |
|---|---|
| `NAME` | Site name. Not unique (26 duplicate-name groups, mostly one AD plus its navaids). |
| `UK Location Indicators - UK AIP GEN 2.4` | ICAO code where one exists. 96 rows, **94 of them not in AD 2**; only EGHC Lands End and EGCJ Sherburn have an AD 2 page. |
| `Postcode`, `Nearest town` | 5 and 9 rows only. |
| `Status` | `ACTIVE` 483, `DISUSED` 188. |
| `Type` | `AD` 352, `HELI` 98, `NAV` 35, blank 188 (mostly disused). |
| `ARP LAT/LONG - WGS84 ddmmss.ss` | `ddmmss.ss` + N/S/E/W, e.g. `524909.00N`, `0015404.00W`. All 671 present. |
| `ELEV (ft) AMSL` | 486 of 773 overall; 482 of 483 active rows. Feet. |
| `IDENT` | `A/G` (42) or `APP` (1) for ADs, 3-letter navaid idents for NAV. 68 rows. |
| `FREQ` | Air/ground MHz for AD (`123.255`, `135.13`), navaid frequencies for NAV. 85 rows. |
| `SENG`, `NENG`, `SCOT` | Chart-sheet membership flags (`P`), 472 / 190 / 67 rows; 74 rows are on more than one sheet. |
| `SHEET 1` … `SHEET 8` | Eight geographic panel flags (see 3.3). |
| `LON HELI` | London Helicopter chart flag, 6 rows. |
| `Civ/Mil Traffic` | `CIVIL` 387, `MILITARY` 92, `MILITARY/CIVIL` 1, blank 293. Unreliable: 53 rows marked CIVIL carry a location indicator and 51 of those have no AD 2 page. |
| `REMARKS` | 101 rows, free text (e.g. "Short, sloping, one-way, occasional use private site"). |
| `Website` | 111 rows. |
| Activity/movement flags (25 columns) | Almost empty: most are 0–13 rows. Not worth extracting. |

### 3.2 What the records are

| Group | Count | Notes |
|---|---|---|
| Active AD | 350 | 2 licensed (EGHC, EGCJ) + 348 unlicensed/military |
| Active HELI | 98 | 85 unlicensed + 13 military |
| Active NAV | 35 | military VOR/TACAN/NDB idents (BSO, BZN, CGY, CWL…), all absent from `out/vors.json` |
| Disused | 188 | all without an ICAO code; shown on the chart as disused |
| **Active without any ICAO code** | **387** | 267 AD + 85 HELI + 35 NAV, i.e. the unlicensed complement |
| **Active with ICAO code, not AD 2** | **94** | 81 AD + 13 HELI, military/foreign (GEN 2.4 codes such as EGUW, EGUN, EGXW) |

So the chart gain over the eAIP is **446 active aerodrome/helicopter sites
(352 unlicensed + 94 coded) + 35 military navaids + 188 disused sites**.
That is large compared with the 116 AD 2 pages.

Label coverage: 49 active AD/HELI have a frequency (48 AD + 1 HELI), 44 have an
ident. The rest would be drawn as name (+ elevation) only, which matches the
chart where an unlicensed strip has no radio.

### 3.3 Chart sheets

`SENG`/`NENG`/`SCOT` are the three 1:500,000 sheets (Southern England & Wales,
Northern England & Northern Ireland, Scotland). `SHEET 1`–`SHEET 8` look like
eight geographic panels; their coordinate ranges are contiguous and overlap the
three sheets:

| Flag | Rows | Lat range | Lon range |
|---|---|---|---|
| SENG | 472 | 50.00–53.80 | −5.67–1.76 |
| NENG | 190 | 52.94–56.18 | −7.02–0.33 |
| SCOT | 67 | 54.63–60.75 | −8.57–−0.85 |
| SHEET 1 | 21 | 56.29–58.58 | −8.57–−3.73 |
| SHEET 2 | 50 | 55.87–60.75 | −4.56–−0.85 |
| SHEET 3 | 24 | 54.31–55.76 | −7.02–−4.03 |
| SHEET 4 | 67 | 54.05–56.27 | −5.29–−0.46 |
| SHEET 5 | 139 | 51.99–54.21 | −4.54–−0.80 |
| SHEET 6 | 284 | 52.03–54.30 | −2.89–1.76 |
| SHEET 7 | 145 | 50.00–52.18 | −5.67–−1.21 |
| SHEET 8 | 308 | 50.55–53.80 | −2.94–1.76 |
| LON HELI | 6 | 51.35–51.55 | −0.66–−0.03 |

The exact meaning of `SHEET 1–8` needs confirming against the chart legend, but
for filtering, `SENG/NENG/SCOT` is enough and is explicit.

### 3.4 Data-quality issues to handle

- Trailing space in some names (`"Bedford  (Thurleigh)"` has a double space).
- 26 duplicate-name groups: key on `(name, type, status)`, never name alone.
- Mixed frequency units in `FREQ`: AD/HELI are MHz; NAV values are VOR MHz
  (`108.2`–`117.6`), VHF MHz (`119.35`–`133.38`) and NDB kHz (`323`, `357`,
  `370`, `386`, `423`). The band must be derived from the value; there is no
  unit column. Values are not consistently 3-dp (`135.13`, `110`), so normalise
  MHz to 3 dp before comparing with chart text.
- `Status`/`Type` blanks: disused rows often have no type. Do not infer a type.
- `Civ/Mil Traffic` cannot be trusted as a military marker (51 "CIVIL" rows
  have a location indicator but no AD 2 page).
- Coordinates are seconds to 2 dp, so precision is about 0.3 m; the KML
  decimal values agree exactly with a DMS conversion (spot-checked).
- No schema/version and NATS explicitly warns the format may change.

## 4. VFR database KML — derived, do not use as source

- 666 `Placemark`s in 3 folders: `CIVIL` 386, `MILITARY` 92, `DISUSED` 188.
- Each placemark: `name`, decimal `coordinates` (lon,lat), inline icon style
  (`civac`/`civheli`), and a `description` that is an HTML copy of the CSV row.
- Compared with the CSV: 5 active civil sites are **missing** (Abbots Bromley,
  Dafen, Preston Capes, Rhigos, Valley Farm (Dunston Heath)), and Long Marston
  is in `CIVIL` although the CSV says `DISUSED`.
- Verdict: redundant. Useful only as an independent check of the DMS conversion
  and as evidence for the icon convention.

## 5. VFR obstacles XLS

Sheets: `Key` (obstacle-type codes), `All` (**10,789 rows**, 22 columns),
`Withdrawn` (0), `Withdrawn 24 Months` (39), `Added` (23), `Revised` (6).
Treat `All` as current; the last three are change logs.

Columns: `Designation/Identification`, `Obstacle Type` (type + newline +
`Single`/`Multi`), `Obstacle Position` (lat + newline + lon, `ddmmss.ss`),
`Elevation AMSL` (`NNN FT`), `Height AGL` (`NNN FT`), `Obstacle Lighting`
(`Yes`/`No`/`Unknown`), `Revision Date` (Excel serial), `Remarks`,
then chart flags: `Southern`, `Northern`, `Scotland`, `Sheet 1`–`Sheet 8`,
`London Heli`, `Orkneys Inset`, `Shetland Inset`.

Profile: 5,788 onshore wind turbines + 3,400 offshore wind turbines = 79 % of
rows; 568 cranes; 214 buildings; 203 radio/TV towers; 201 offshore platforms.
Height AGL 66–1,221 ft (so not strictly the "100 m AGL and above" the page
says); lighting is `Unknown` on 7,900 rows. Chart membership: Southern 2,872,
Northern 5,132, Scotland 3,738 rows.

This is a plausible chart overlay (turbine/mast symbols with height). It is
BIFF8 XLS, so reading it needs `xlrd` (added as a dependency in E40);
`eaip/vfr.py` now reads the `All` sheet and `scripts/export_all.py` writes
`obstacles.json` plus the `obstacles-meta.json` sidecar. The XML edition of the
parent UK ICAO Obstacle Dataset Area 1 avoids XLS but is a bigger AIXM-style
format.

## 6. VRP list — a second source worth refreshing

`404` rows, columns `VRP name, Latitude, Longitude, Associated Aerodrome, ICAO
Code, Valid From`; coordinates are `ddmmss` (some with decimals). 70
aerodromes/units. caa-map's hand-made `vrps.json` has 420 entries: 7 current
dataset names are missing from it and 23 of its names are no longer in the
dataset (e.g. `A1/M18 Wadworth Interchange`, `Alston`, `Goole Docks`). The
dataset is also the source for E9's VRP half.

## 7. Other candidate sources (not downloaded in this review)

From the Digital Datasets page, in likely order of value:

1. **LAC and PC Sector Dataset** (XML/KML, AIRAC) — sector volumes and "Area
   Control service frequency allocations". Candidate for the empty/ambiguous
   airspace frequencies (`frequency`, `frequency_eaip`) and the Prestwick
   question in PLAN.
2. **SSR Code List** (XLSX, AIRAC) — candidate for the `squawk` field, which is
   empty on every exported airspace.
3. **UK ICAO AIP Dataset** (XML/KML, AIRAC) — the AIP as structured data. Could
   eventually replace HTML scraping, but is a much larger change.
4. **UK ICAO Obstacle Dataset Area 1** (XML/XLS) — parent of the VFR obstacle
   list; use if the XLS proves awkward.
5. **UAS Flight Restrictions** (XML/KML) — UAS-only; probably not chart
   furniture.

**MATZ** is not in any non-eAIP source reviewed here, but it is published in the
NATS eAIP at ENR 2.2 paragraph 2.4 (E9/E60), so no non-eAIP dataset is needed.
The frequency reference cards are PDF only, so they are a manual cross-check,
not a dataset.

## 8. Gap analysis against caa-map

| caa-map file | Current source | VFR database contribution |
|---|---|---|
| `airfields.json` | 4 hand-made entries (EGKK/EGKR/EGMD) | 446 extra active AD/HELI sites (no ICAO for 352), elevation for all but one, A/G frequency for 49; 188 disused |
| `vrps.json` | 420 hand-made entries | The VRP dataset gives 404 current ones (7 new, 23 stale) |
| `vors.json` | 21 civil VORs from ENR-4.1 | 35 military NAV rows (23 with idents); not duplicates of ENR-4.1 |
| obstacles | none | 10,789 VFR obstacles with height and chart flags |
| `matz.json` | eAIP ENR 2.2 paragraph 2.4 via `matz_raw.json` (E60) | nothing (the VFR database has no MATZ rows) |
| airspace `squawk` | empty | SSR list is the candidate (not reviewed) |

## 9. Extraction plan

### Phase 1 — offline CSV parser (no network)

New `eaip/vfr.py`:

```python
parse_vfr_csv(text: str) -> list[dict]   # pure, offline-testable
```

Rules:
- Skip lines with no ARP coordinate (region headers and blank rows).
- Parse `ddmmss.ss` + hemisphere to WGS84 decimal degrees; reuse the arithmetic
  already in `eaip/airspace/boundary.py` (`_coordinate`) rather than adding a
  parser. Assert the result against the KML spot-checks.
- Keep `status`/`type` verbatim (lower-case normalisation only); do not infer a
  missing type.
- Key records by `(name, type, status)`; expose a stable `id` only when an ICAO
  code exists.
- Convert `FREQ`: AD/HELI → `frequency` (MHz string, 3 dp) and
  `frequency_kind="air_ground"`; NAV → `frequency` + a derived
  `band` (`vhf`/`ndb`/`tacan`-unknown) and a flag when the band cannot be
  determined from the value alone.
- Parse `SENG`/`NENG`/`SCOT`/`SHEET n`/`LON HELI` into lists.
- Convert `ELEV (ft) AMSL` to int feet; `None` when blank.

Proposed JSON (one file, `vfr_sites.json`; a `type` field separates AD/HELI/NAV):

```json
[{
  "name": "Brimpton",
  "icao": null,
  "type": "AD",
  "status": "ACTIVE",
  "location": {"lat": 51.38388888888889, "lng": -1.17},
  "elevation_ft": 190,
  "ident": "A/G",
  "frequency": "135.130",
  "frequency_kind": "air_ground",
  "charts": ["SENG"],
  "panels": [8],
  "remarks": "Training AD and ultra-light site - see UK AIP ENR 5.5.",
  "source": "NATS VFR database 2026-10-29"
}]
```

Tests (`tests/test_vfr.py`) against a small tracked fixture
`tests/fixtures/vfr_db_sample.csv` (CSV is not covered by the blanket
`*.html` ignore): counts, header/blank skipping, E/W conversion, duplicate
names, MHz vs kHz, sheet flags, blank elevation. Target: every one of the 671
rows parses, no silent skips.

### Phase 2 — fetching and discovery

The filenames are dated, so never hardcode them. Add to the same module:

```python
VFR_RESOURCES_URL = ".../Charts/vfr-charts/Resources/"
discover_vfr_downloads(html) -> dict   # {"csv": url, "kml": url, "date": "2026-10-29"}
download_vfr_database(cache_root, opener=...) -> Path
```

Follow the existing `eaip/fetch.py` conventions: one request at a time, 2 s
delay, atomic `.part` + `os.replace`, date-stamped cache directory (e.g.
`.cache/vfr-db/2026-10-29/`), a `manifest.json` with URL/size/sha256, no retries,
abort on 403/429. Validate the CSV header row (exact 70-column signature) and
row count; fail loudly if NATS changes the format, as the page warns.

Do not fetch the KML at all — 2.6 MB for data that the CSV already contains.

### Phase 3 — export and contract

New `scripts/export_vfr.py` (kept out of `export_all.py`, because that command is
offline page-cache based):

```
export_vfr.py --csv <file> --out-dir out/
```

Options to decide with caa-map:
1. Add the VFR sites **inside** `airfields.json` (`id` null for unlicensed), or
   write a separate `vfr_sites.json`. Recommended: separate file, so caa-map can
   style unlicensed/disused sites differently and merge only where it wants.
2. Whether disused sites are drawn by default (the chart does show them).
3. Whether `HELI` sites go to `airfields.json` or a separate layer.
4. Whether military NAV rows belong in `vors.json` or in the new file.

### Phase 4 — obstacles (implemented in E40)

`eaip/vfr.py` reads `All` from the XLS with the same DMS conversion,
`Height AGL`/`Elevation AMSL` parsed to int feet and the chart flags.
`scripts/export_all.py` writes `obstacles.json` (`id`, `type`, `structure`,
`location`, `elevation_ft`, `height_ft`, `lighting`, `revision_date`,
`remarks`, `charts`) plus `obstacles-meta.json`. `xlrd` is the chosen
dependency; no CSV conversion or XML parent dataset is used.

### Phase 5 — VRPs

Reuse the same downloader for
`.../Publications/digital-datasets/VRP/EG_VRP_DS_AREA1_FULL_<date>_CSV.zip`,
parse the 6 columns, write `vrps.json` in the existing shape (`name`,
`location`). This closes the VRP half of E9 and replaces the 420 hand-made
entries with 404 current ones (7 additions, 23 removals to review).

## 10. Risks / open questions

- **Licence/redistribution:** the page says NATS cannot guarantee accuracy and
  points to its terms. Confirm that storing the data in the repo/JSON and
  publishing a derived chart is acceptable before committing any output (the
  downloaded files here stay in `tmp/`).
- **Format drift:** no version; the page warns formats may change. Validate the
  header and abort on change.
- **NAV frequency units** are ambiguous from the value alone; for airfields
  (the main use) this is not a problem.
- **Sheet semantics:** `SHEET 1–8` is inferred from coordinate ranges; confirm
  before using it as the only filter.
- **Obstacle threshold:** the file is not strictly ≥100 m AGL (min 66 ft), so
  copying the "100 m AGL" description into docs would be wrong.
- **MATZ** is now sourced from eAIP ENR 2.2 paragraph 2.4 (E9/E60), not from
  this dataset. **Airspace frequencies/squawk** remain out of scope here; the
  Digital Datasets page gives candidates but they are not reviewed.

## 11. Appendix — artefacts and reproduction

Everything downloaded is in `tmp/vfr-review/` (2.6 MB KML, 96 KB CSV, 2.4 MB
obstacle XLS, 28 KB VRP CSV, form XLS). Scratch scripts: `analyze_csv.py`,
`analyze_csv2.py`, `analyze_kml.py`, `analyze_kml2.py`, `gap.py`, `gap2.py`,
`more.py`, `final_stats.py`. `/tmp/` was added to `.gitignore`; no library or
test code was changed (only this report and the PROGRESS note were added).

Key numbers to assert in tests later: 773 raw rows, 4 headers, 98 blanks,
671 data rows, 483 active + 188 disused, 96 with ICAO codes (2 in AD 2),
352 active unlicensed AD/HELI, 98 HELI, 35 NAV, 26 duplicate-name groups,
666 KML placemarks, 10,789 obstacles, 404 VRPs.

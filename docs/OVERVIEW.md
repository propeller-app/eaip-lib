# eaip-lib Overview

Updated 2026-12-30 (L10b).

## 1. Purpose and entry points

Python library that fetches and parses the NATS UK eAIP and exports JSON for the
sibling `../caa-map` VFR chart project. Async via `aiohttp`/`aiofiles`, HTML
parsing via BeautifulSoup, geo conversion via `geopy`.

- Library entry point: the `eaip` package (`eaip/__init__.py`); high-level
  calls are `await eaip.get_airfield(...)`, `get_airfields(...)`,
  `get_airfields_icao(...)`, `get_airfields_iter(...)`.
- Offline export script: `scripts/export_all.py` writes JSON from saved eAIP
  pages (fixtures by default, or `.cache/eaip-lib/<date>` with `--date`, or an
  explicit `--pages-dir`).
- Fetch script: `scripts/fetch_eaip.py` saves menu, ENR and AD 2 pages into the
  repo-local cache (live network only when told).
- Python 3.14 via `uv run <cmd>`; deps in `requirements.txt` (unpinned).

Commands:
- Tests: `uv run python -m unittest discover -s tests` (651 tests offline).
- Export fixtures: `PYTHONPATH=. uv run python scripts/export_all.py`.
- Export cached AIRAC: `PYTHONPATH=. uv run python scripts/export_all.py --date 2026-12-24 --out-dir <dir>`.
- Fetch (live, only when told): `PYTHONPATH=. uv run python scripts/fetch_eaip.py --date <date> --pages enr|ad2|all`.

## 2. Source files

| File | One line |
|---|---|
| `eaip/__init__.py` | eAIP fetching/parsing entry points, AIRAC arithmetic (`airac_effective_date`/`next_airac_date`), `__get_current_version` (zero HTTP requests), pickle cache helpers |
| `eaip/fetch.py` | Fetches 12 ENR pages + menu + 116 AD 2 pages into `.cache/eaip-lib/<date>/` with manifest |
| `eaip/export.py` | JSON writers for CTA/CTR/TMA, danger, navaids, AD 2.19, LARS, FMC, MATZ, military ATZ, airfields, aerial sites, bird areas, ENR-5.3, ENR-5.2 AIAA/ATA, TMZ/RMZ, FIR/UIR, VFR/VRP/obstacles and sidecars |
| `eaip/airfield.py` | `Airfield` object: ICAO, name, geog, hours, contacts, runways, radios, airspace, charts from AD-2 sections 2.1–2.24 |
| `eaip/runway.py` | `Runway`: designation, bearing, dimensions, surface, geog, elevation, PAPI, TORA/TODA/ASDA/LDA |
| `eaip/radio.py` | `RadioFrequency`: service designation, callsign, frequency (MHz), hours, remarks |
| `eaip/hours.py` | `OperatingHours`/`OperatingWeek` dataclasses + parser from eAIP hour strings |
| `eaip/enr21.py` | ENR-2.1 airspace parsing, CTR/FMC fields, TMZ/RMZ remark flags |
| `eaip/enr22.py` | ENR-2.2 MATZ rows (raw records) |
| `eaip/enr41.py` | ENR-4.1 navaid records |
| `eaip/enr52.py` | ENR-5.2 3-column table (AIAA/ATA exported; 79 other rows parsed, unexported) |
| `eaip/enr53.py` | ENR-5.3 hazard records (HIRTA, GVS, laser exported; other categories parsed) |
| `eaip/enr55.py` | ENR-5.5 aerial activity sites |
| `eaip/enr56.py` | ENR-5.6 bird sanctuaries |
| `eaip/enr618.py` | ENR 6-18 altimeter setting region chart: vector extraction, conic fit, topology and `asr.json` |
| `eaip/vfr.py` | NATS VFR/VRP/obstacle dataset cache and CSV/XLS parsers |
| `eaip/airspace/airspace.py` | `Airspace`: designation, lateral geometry, vertical limits, class, callsign, transition alt, hours, remarks |
| `eaip/airspace/boundary.py` | Boundary parser (`parse_ad2_boundary`) used by exports |
| `eaip/airspace/geog.py` | `Geog` ABC base for geometry/vertical objects |
| `eaip/airspace/lateral/{line,arc,circle,parallel}.py` | Legacy lateral classes still used by `eaip/airfield.py` (E5c/L2 open) |
| `eaip/airspace/vertical/{altitude,level}.py` | `Altitude` (FT ALT/AGL), `Level` (SFC / FLxxx) |
| `scripts/fetch_eaip.py` | CLI to fetch eAIP pages into the cache |
| `scripts/export_all.py` | Offline export CLI: writes 37 JSON files from one cache/directory (23 data/meta + 14 failure/skipped sidecars), plus optional `asr.json` when the ENR 6-18 PDF is cached |
| `tests/` | 651 offline unittest tests (`test_*.py`), fixtures in `tests/fixtures/` |

## 3. Public API

- `eaip.get_airfields_icao(eaip_date=None) -> List[str]` — ICAO codes from the eAIP menu page; awaits version lookup when `eaip_date` is None (await bug fixed earlier and covered by `tests/test_airfields_icao.py`).
- `eaip.get_airfield(icao, eaip_date=None, bypass_cache=False) -> Airfield` — one airfield (pickled cache).
- `eaip.get_airfields(eaip_date=None, bypass_cache=False) -> List[Airfield]` — all airfields (gathered).
- `eaip.get_airfields_iter(...) -> AsyncIterator[Airfield]` — async iterator equivalent.
- `eaip.get_airfield_from_raw_html(html, eaip_date) -> Airfield` — parse saved HTML offline.
- `eaip.get_formatted_date(dt) -> str` — `%Y-%m-%d` used in eAIP URLs.
- `airac_effective_date`/`next_airac_date` — AIRAC cycle arithmetic used for zero-request latest-release discovery.
- Object accessors are `cached_property`: `Airfield` → `icao, name, geog, opening_hours, contact_phone, contact_email, website, address, runways, radios, airspace, ppr, charts`; `Runway` → designation, bearing, dimensions, surface_type, geog, elevation, papi, tora/toda/asda/lda; `RadioFrequency` → designation, callsign, frequency, operating_hours, remarks; `Airspace` → designation, lateral (legacy Circle/[Line/Arc/Parallel]), vertical (upper, lower), class_, callsign, language, transition_alt, operating_hours, remarks; `OperatingHours` → hours/summer `OperatingWeek`, is_24_hr, is_daylight.

## 4. Data extracted / exported

- **AD 2** (116 aerodromes): airfields.json (name, ICAO, location, elevation, runways, frequencies,
  services, charts, light_beacon, source date); AD 2.19 `aerodrome_navaids.json` (59 NDB + 49 DME;
  other 282 coordinate rows unexported); `atzs.json`, `ctrs.json`, `tmz_rmz.json` (7 records, 0
  failures; LAND'S END RMZ arc centre `(STM NDB)` now parses); `fmcs.json` (30; 28 with parsed `boundary`, 2 reported in `fmc_failures.json` for unclosed/point-radius prose); `lars.json` (27); `military_atzs.json` (36; 2 null
  centres); `matz_raw.json` (27, Warton null core).
- **ENR**: `ctas.json` (383), `tma.json` (39), `fir_uir.json` (4), `danger.json` (268, each with
  strict `activated_by_notam` from printed ENR-5.1 activation text; 1,193 skipped:
  227 AUP/UUP + 966 uas_only), `navaids.json` (33), `aerial_sites.json` (380), `bird_areas.json` (19),
  `enr53_hazards.json` (96: HIRTA 38, GVS 40, laser 18), `aiaa_ata.json` (14: 9 AIAA + 5 ATA).
- **ENR 6-18 chart** (optional when `EG-ENR-6-18.pdf` is cached): `asr.json` with the 20 ENR 1.7
  ASR regions (all closed valid polygons, no `SCOTTISH`, no gaps), shared boundary segments (source
  `dotted`/`fir`/`connector`, adjacent regions), top-level `connectors` (source `connector`, length
  NM, adjacent regions, `over_3_nm`/`flag`) and `fir_edges` (FIR outer edges replacing straight
  connectors), chart `AERO INFO DATE`, conic-fit diagnostics with >3 NM outliers classified as
  FIR/CTA annotations, and coordinate-pairing audit in lat/lon.
- **External datasets**: `vfr_sites.json` (671, dataset 2026-10-29; 1 failure Woodvale row 546),
  `vrps.json` (404, dataset 2026-09-03), `obstacles.json` (10,789, dataset 2026-11-26) +
  `obstacles-meta.json`.
- **Sidecars**: 14 failure/skipped files (`enr_failures`, `skipped_airspaces`, `danger_skipped`,
  `vors_skipped`, failure files for AD 2, aerial/bird/enr53/aiaa_ata/fmc/lars/matz/military/tmz_rmz).
  On 2026-12-24: failures are 0 except `fmc_failures.json` (2) and the VFR failure printed to
  stderr; `tmz_rmz_failures.json` is 0, `danger_skipped` 1,193, `skipped_airspaces` 11,
  `vors_skipped` 33.
- Coordinates are WGS84 decimal degrees; units are metres, nautical miles, feet and MHz/string units
  as documented in the records (`uom` on structured numeric values). The `ppr` flag remains hardcoded
  `False`; DME elevations and remark `<br/>` joins are open defects (L16).

## 5. Fetching, caching, rate handling

- Base URLs: `https://www.aurora.nats.co.uk/htmlAIP/Publications/{YYYY-MM-DD}-AIRAC/html/...`.
- Latest-release discovery (`__get_current_version`) returns `airac_effective_date(today)` with zero
  HTTP requests (L1; the old ~30-request per-day probe and E3b are gone). `eaip_date` override skips
  discovery.
- Fetched-HTML cache: `.cache/eaip-lib/<date>/` (repo-local, with manifest and hashes); 2026-11-26
  and 2026-12-24 caches exist. External dataset caches: `.cache/vfr-db/<date>`, `.cache/vrp/<date>`,
  `.cache/obstacles/<date>`. Pickle cache of `Airfield` objects at `~/.cache/eaip-lib`; no expiry
  (L16). No rate limiting; one request at a time per repo rule.

## 6. Known defects / limits

- Permanent failure (L10): Woodvale VFR row 546 prints NAV FREQ `121`, neither an unambiguous MHz
  nor NAV kHz value, so its frequency stays null and stderr reports `frequency '121' is not an
  unambiguous MHz or NAV kHz value`; cached ENR-5.5/2.2 print 121.005 and no EGOW AD 2 page is
  cached. No frequency is guessed. LAND'S END RMZ (EGHC) AD 2.17 arc centre
  `495451N 0061728W (STM NDB)` now parses (L10b): a bracketed navaid name straight after an arc or
  circle centre's coordinates is ignored, while the centre still comes only from the printed
  digits and other unknown text fails; `tmz_rmz_failures.json` is empty and the record has a closed
  67-point boundary. ABERDEEN CTA 3 parses on 2026-12-24.
- E5c/L2: compass-worded arcs raise `BoundaryError`; `airfield.py` still uses legacy lateral classes;
  `Line.end` reads `airspace.lateral_lines[self.index + 1]`, but `index` is the regex-type ordinal
  (Line=0/Arc=1/Parallel=2), not the segment position.
- Exclusions held in remarks are unread (BELFAST TMA 1, BRIZE NORTON CTR `exclusions == []`).
- L975 Crossing Area unverified; pickle-cache expiry and `Airfield.ppr` hardcoded False open;
  AD 2.19 DME elevation missing and remark `<br/>` joins lack spaces (L16).
- ENR 5.2 remaining 79 rows and ENR 5.3 other categories / 29 small HIRTAs await chart-visibility
  decisions (L15/L8); ENR 3.1/3.2/4.4 fetched not parsed; L9 links the 2 overlapping hospital
  helipads (Southmead, Ysbyty Gwynedd) to their VFR HELI sites by shared `dedupe_key`; and

## 7. Tests

- Offline unittest files `tests/test_*.py` with fixtures in `tests/fixtures/` plus invented-data
  tests; 651 tests total (full suite 651/651 OK on 2026-12-30). Run with
  `uv run python -m unittest discover -s tests`. No pytest config; the root `Makefile` is
  Sphinx-only (`make -C docs html` only when told).

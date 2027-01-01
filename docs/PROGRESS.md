# PROGRESS

## 2026-11-15
- Done: Added docs/OVERVIEW.md (read-only repo overview: entry points, per-file summary, public API, extracted data/schema, fetching/caching, Python 3.14 risks, tests).
- Next: Implement ENR-2.1 standalone airspace extraction (`EAIP_AIRSPACES_URL` is defined but unused).
- Issues: `get_airfields_icao` misses `await` on `__get_current_version()` when `eaip_date=None`; `Line.end` uses wrong index; latest-release discovery fires ~30 concurrent requests (impolite); test hits live network.

## 2026-11-18
- Done: E1 complete. `tests/airfield.py` -> `tests/test_airfield.py` (unittest, sync, no network); parses `tests/fixtures/EG-AD-2.EGKR.html` via `get_airfield_from_raw_html(html, datetime.datetime(2026, 1, 22))` and asserts icao EGKR, name Redhill, ARP 51.213611/-0.138611 (delta 0.01), >=1 runway, >=1 radio. `unittest discover` passes 5/5, also passes with sockets/DNS blocked.
- Next: E2 (missing `await` in `get_airfields_icao`).
- Issues: fixture is ignored by `.gitignore` (blanket `*.html`, added at line 41) and by `.ignore`, so it needs `git add -f`; PLAN E1's "fixed date string" is actually a `datetime.datetime` (a str raises `AttributeError` in `get_formatted_date`).
- Issues (pre-existing, not E1): `RadioFrequency.frequency` raises `AttributeError: 'NoneType'` on one EGKR 2.18 row (`(\d{3}\.\d{3}) MHz` doesn't match its data[2]); 2.12 parses six designations (07L/25R/07R/25L/18/36) from the fixture.

## 2026-11-18 (E2)
- Done: added the missing `await` at `eaip/__init__.py:104` (`eaip_date = await __get_current_version()`); one line, nothing else in the module touched.
- Done: new `tests/test_airfields_icao.py` (``IsolatedAsyncioTestCase``, `eaip_date=None`): patches `eaip.__get_current_version` with an `AsyncMock` returning `datetime.datetime(2026, 1, 22)` and `eaip.aiohttp.ClientSession` with a fake async-CM returning a 2-entry EGKR/EGLL menu snippet; asserts one await, URL uses `2026-01-22`, and the ICAO list. Failed with `AttributeError: 'coroutine' object has no attribute 'strftime'` before the fix, passes after.
- Next: E3 (compute the AIRAC date instead of probing).
- Issues: `unittest discover` now 7/7 OK, and 7/7 OK with `socket.connect`/`connect_ex`/`create_connection`/`getaddrinfo` raising. Test double lives in `tests/`, no fixtures added, no network.

## 2026-11-18 (E3, modified by human)
- Done: added `EAIP_AIRAC_EPOCH = datetime.datetime(2026, 10, 29)`, `EAIP_AIRAC_CYCLE_DAYS = 28`, and pure `airac_effective_date(on)` / `next_airac_date(on)` (floor division on days since epoch, so pre-epoch dates work; naive midnight `datetime.datetime`; `None` defaults to `date.today()` only at the edge). Additions only — probe and its callers untouched, nothing wired in.
- Done: `tests/test_airac.py` (10 tests) covers epoch, +/-1 day, the full 2026 sequence (01-22 ... 12-24), the 2026/2027 boundary, pre-epoch dates incl. 2026-01-22 and 2026-01-21, date==datetime inputs, and naive-midnight return.
- Result: `unittest discover` 17/17 OK; 17/17 also with sockets/DNS blocked. New tests failed with `AttributeError: module 'eaip' has no attribute 'airac_effective_date'` before implementation.
- Issues: PLAN E3 still says "replace the ~30-request probe", which contradicts the human's modification; probe remains, so E3's original acceptance is only partly met. `.gitignore` still force-adds fixtures.

## 2026-11-18 (E4)
- Done: new `eaip/enr21.py` with pure `parse_enr21(html) -> list[dict]`: 419 records (418 main table + BRIZE NORTON CTR from the ENR-2.1.1 table, `row_id` None). Fields: row_id, name, boundary_text (raw, unparsed, incl. "Same extent as ..."), bands (list of {upper, lower, minimum, class}; 12 records have 2 bands), units ({name, callsign, language, hours, frequencies}), remarks (`<br>` -> `\n`).
- Done: `tests/test_enr21.py` (10 tests) passes; `unittest discover` 27/27 and 27/27 with sockets/DNS blocked. Failed with ImportError before the module existed.
- Values verified from fixture: BERRY HEAD CTA 6 (1490/1494-1497/1500-1514/1518), COTSWOLD CTA 11 (4264/4268-4271/4274-4291 + 1020_700 4297-4313), LONDON UIR (570/572/573-576/579-615), PEPZE CTA 9 (11028/11041/11044), BRIZE (16816/16817/16818/16823-16827).
- Issues: BRIZE frequency text keeps its "MHz" suffix ("119.005 MHz") and BRIZE's callsign cell has bare-text language/hours — E8 must normalise both; `TFREQUENCY;ANNOTATION` text is excluded from `frequencies` (kept nowhere yet).

## 2026-11-18 (E5a)
- Done: new `eaip/airspace/boundary.py` with pure `parse_boundary(text) -> [{lat,lng}]` and `parse_boundaries(records) -> (parsed, failed)`: vertices, clockwise/anti-clockwise arcs (stated radius, <=3 deg step, endpoints exact), lines of latitude (<=0.5 deg longitude step), optional `(label)` after a vertex, `to -`, `- thence`, `centred`/`centered`; refuses anything else with `BoundaryError` naming the fragment. Stdlib `math` only.
- Done: `tests/test_boundary.py` (18 tests) covers coordinate conversion, BERRY HEAD CTA 6 (5 points), BRIZE (decimal 5.5 NM, "centered"), LONDON TMA 1 0.9 deg sliver, real north-crossing arcs (ABERDEEN CTA 1 cw, EDINBURGH CTA 2 acw), four synthetic north/cardinal arcs, Daventry label, LONDON FIR latitude densification, and the 419-record run.
- Result: 416/419 parse; expected failures only LONDON UIR, SCOTTISH UIR (Same extent) and LONDON GATWICK CTA ("but excluding the Gatwick CTR."). `unittest discover` 45/45 OK, and 45/45 with sockets/DNS blocked. New test failed with ModuleNotFoundError before the module existed.
- Areas (spherical, report only): BRIZE NORTON CTR 131.8 sq NM, BERRY HEAD CTA 6 591.4 sq NM.
- Issues: compass-worded arcs ("thence south/north") are deliberately out of scope (E5c, tangent rule, Redhill test); legacy `Line.end`/lateral classes untouched and marked superseded in PLAN Known issues.

## 2026-11-18 (E5b)
- Done: `parse_boundaries` now returns `{name, points, exclusions, origin}` per record. A trailing `but excluding the <X>.` is stripped before parsing and recorded in `exclusions` (no geometry subtracted); `Same extent as <NAME>` copies the target's points, records the sentence in `origin`, and resolves chains/missing/failed targets into `failed` with named messages. `parse_boundary` itself is unchanged and still strict.
- Result: all 419 records parsed, 0 failed; only LONDON GATWICK CTA has `exclusions == ['Gatwick CTR']`; LONDON UIR points == LONDON FIR, SCOTTISH UIR == SCOTTISH FIR; every record closed. Prose scan of all 419 `boundary_text` found `excluding` only in Gatwick; `except`/`within`/`bounded by`/`including` had zero hits.
- Tests: 23 boundary tests (5 new: all-records 419/0, missing target, failed target, chain, general exclusion rule + end-anchored rejection) and 50/50 suite OK, also 50/50 with sockets/DNS blocked. New tests failed first (3 failures) before implementation.
- Issues: remark-only exclusions (BELFAST TMA 1, BRIZE NORTON CTR) remain unread and are recorded in PLAN Known issues; L975 "bounded by" remarks flagged for E6/E8.

## 2026-11-19 (E6a)
- Done: new `eaip/enr51.py` with `parse_enr51(html) -> list[dict]`: 1307 records (446 Danger / 2 Prohibited / 859 Restricted). Fields: `row_id`, `ident`, `name`, `section`, `boundary_text` (raw, whitespace-normalised), `limits` (`{'upper', 'lower'}`, each `{value, uom, code, annotation, text}` from the hidden TAIRSPACE_VOLUME tags), `remarks` (`<br>` -> `\n`), `activation` (TAIRSPACE_ACTIVATION texts). Dividers/header rows skipped; identity is the CODE_ID/TXT_NAME pair, never `row_id`.
- Done: `tests/test_enr51.py` (13 tests): 1307 records, unique stripped idents, section counts, field-by-field EGD001 (33) / EGD005B (136) / EGD005A (123) / EGD003Z1 (61) / EGD714BZ1 (5519) / EGR157 (6155, 5 arcs), EGR1U001A (6580, upper 2000 FT AGL at 6583), 211 circles / 7 M-FT circles / 147 latitude records, EGD012 (583) coastline phrase, EGR160 (6191/6193) Thames sentence. Failed with ModuleNotFoundError first, passes now.
- Result: `uv run python -m unittest discover -s tests` 63/63 OK; 63/63 with sockets/DNS blocked (throwaway `/tmp/opencode/no_net_runner.py`).
- Next: E6b geometry, per PLAN decisions 1-5 (latitude reuse, M/FT -> NM circles keeping printed radius/unit, trailing `Excluding ...` as an exclusion note, coastline/river chords flagged approximate in an `approximations` list, circles "centred at" vs arcs "centred on").
- Issues: `boundary_text` keeps 156 records outside the three grammars (147 latitude, 6 coastline/river, 7 M/FT circles, 1 Thames exclusion; 5 overlap), deliberately unparsed in E6a; E6b must handle or flag them.

## 2026-11-19 (E6b)
- Done: added public `circle_points(centre, radius_nm)` to `eaip/airspace/boundary.py`: 120 clockwise 3-degree segments from due north, 121 points, last point an exact copy of the first. No existing function changed.
- Done: new `parse_enr51_boundary(text)` and `parse_enr51_boundaries(records)` in `eaip/enr51.py`. Order: trailing `Excluding ...` -> exclusion note (EGR160), strict `A circle, ...` -> ring (NM as printed, M/1852, FT*0.3048/1852, printed radius/unit kept), `then along ... to` -> straight chord plus printed phrase in `approximations`, then `parse_boundary`. Results keyed by ident; one `BoundaryError` goes to `failures` without stopping the rest.
- Result: 1307/1307 parsed, 0 failures: 1096 polygons, 211 circles. 6 records flagged approximate with 7 phrases (EGD012, EGD031, EGD138D, EGD401, EGD710 x2, EGD802); EGR160 has the Thames exclusion; all shapes closed; 1089 direct-parser results unchanged.
- Tests: 4 new `circle_points` tests in `tests/test_boundary.py` and 9 in new `tests/test_enr51_boundary.py`; suite now 76/76 OK, and 76/76 with sockets/DNS blocked. New tests failed with ImportError first.
- Areas (report only, sq NM): largest EGD901Z1 20595.5, EGD901 18037.4, EGD219HZ1 16217.2; smallest EGR1U094 0.0107, EGR1U091 0.0393, EGR7U006J 0.0413. PLAN E6b ticked, E3b added, the two already-fixed Known issues removed.

## 2026-11-19 (E7)
- Done: new `eaip/enr41.py` with `parse_enr41(html)` -> 54 raw records in document order: 20 VOR/DME, 1 VOR, 31 DME, 2 NDB. Own DMS/variation parsers; no shared-file changes. One record per printed row; VOR/DME kept as `components` (E8 may split).
- Done: `tests/test_enr41.py` (15 tests) covers counts, type/component totals, ADN/PTH/LON/HEN/BEN field values, 5 hours annotations, 21 declinations, 54 magnetic variations, and strict errors. Tests failed with ModuleNotFoundError first.
- Result: `uv run python -m unittest discover -s tests` 91/91 OK; 91/91 with sockets/DNS blocked via `/tmp/opencode/no_net_runner.py`.
- Issues: fixture contradicts two task notes: LON has 113 FT elevation (not None); PTH is the VOR-only row and has no DME channel. VOR/DME rows have no `VAL_GHOST_FREQ`; `paired_frequency` is only on DME-only rows. PLAN E7 ticked; E8 note added.

## 2026-11-20 (E8a)
- Done: new `eaip/export.py` with `export_airspaces(records, boundaries)` and `write_airspace_files(html, out_dir)`. Routes by name keyword (TMA/CTR/CTA; ambiguous raises), one entry per band with `band_index`, and FIR/UIR/OCA to `skipped_airspaces.json`. Entry keys: name, upper_limit, lower_limit, _class, frequency, squawk, boundary, band_index, frequencies, exclusions, source.
- Done: new `tests/test_export_airspace.py` (12 tests): 382 CTA / 1 CTR / 39 TMA / 6 skipped, 11-key shape, FL-spacing and limit regex, LONDON GATWICK CTA, NORTH SEA CTA 1 two-band duplicate boundary, LONDON TMA 1, temp-dir round trip, and strictness (ambiguous name, bad frequency, bad class, no frequency). Tests failed with ModuleNotFoundError first.
- Result: `uv run python -m unittest discover -s tests` 103/103 OK (91 before); 103/103 with sockets/DNS blocked. `write_airspace_files` run once to `out/`: ctas 450091 B, ctrs 2646 B, tma 46063 B, skipped 539 B. `out/` added to `.gitignore` (it was not ignored).
- Issues: BRIZE NORTON CTR prints frequencies with a " MHz" suffix ("119.005 MHz"), so the parser accepts an optional trailing MHz unit instead of failing the whole export; its first unit's first frequency is 119.005. LONDON GATWICK CTA's first frequency is 118.950, not the old hand-made 126.825. 176/419 records have more than one distinct frequency; every exported `squawk` is "". No duplicate names and no ambiguous keyword names; all 419 boundaries parsed. PLAN E8 split into E8a [x] and E8b [ ].

## 2026-11-20 (E8b)
- Done: added `export_danger`, `export_vors` and `write_danger_vors_files` to `eaip/export.py` (E8a functions untouched). danger: 1035 exported (AGL 661, ALT 315, FL 59) + 272 skipped (AUP 227, UNL 45); all 6 approximate records exported and flagged. vors: 21 exported (20 VOR/DME + PTH) + 33 skipped (31 DME, 2 NDB).
- Done: new `tests/test_export_danger_vors.py` (15 tests) covers counts/reasons, 9-key shapes, renderer digit rule, approximate flags, EGD001/EGR1U001A/EGD064A/EGD005A, EGR160 skip, ADN/PTH, magnetic-variation fallback, strictness, and the four-file round trip. Tests failed first with ImportError.
- Result: `uv run python -m unittest discover -s tests` 118/118 OK (103 before); 118/118 with sockets/DNS blocked. `write_danger_vors_files` run once to `out/`: danger 2,765,606 B, danger_skipped 31,422 B, vors 5,448 B, vors_skipped 3,045 B.
- Issues: EGR160 has upper UNL, so it is skipped and its River Thames exclusion is not in danger.json (checked on the parsed boundary instead); this differs from the task's named-record expectation. All 21 VORs have a declination, so the fixture never exercises the magnetic_variation fallback (tested synthetically). No exported danger record has a non-standard lower limit. SUM rotation is -0.0 (negative zero). PLAN E8b ticked and E8c added.

## 2026-11-20 (E8c)
- Done: `parse_enr21` units now carry `frequency_annotations`, aligned 1:1 with `frequencies` (collapsed text or None); annotation ids are validated (conflicting duplicate text or orphan annotation raises). Fixture: 849 frequencies, 302 annotated.
- Done: `eaip.export.select_frequency` skips annotations containing "instructed by atc"/"emergency" (constant `SECONDARY_FREQUENCY_MARKERS`), picks the first non-secondary frequency in the first qualifying unit, falls back to the first frequency, and flags >1 distinct non-secondary value. CTA/CTR/TMA entries gain `frequency_annotation` and `frequency_ambiguous`; only LONDON GATWICK CTA changes (118.950 -> 126.825, the old hand-made value).
- Done: danger `ident` is now the label form (`EGD044` -> `D044`) with `eaip_ident` kept; bad prefix or duplicate labels raise. VOR rotation no longer produces -0.0. New `scripts/frequency_check.py` writes the 177/422 ambiguous entries to `out/frequency_check.txt` (832 lines).
- Result: `uv run python -m unittest discover -s tests` 134/134 OK (118 before); 134/134 with sockets/DNS blocked. PLAN E8c ticked, E8d manual chart check added with the verified frequency table.
- Issues: `frequency_annotations` is a new unit key, so the four all-unannotated unit expectations in `tests/test_enr21.py` and the export key sets in the E8a/E8b tests had to be updated mechanically (existing assertions otherwise unchanged); no other deviation.

## 2026-11-26 (E8e)
- Done: read-only survey of the E8d evidence; exactly one rule reproduces 109/109 checked records (first unit; blank when its name ends `ACC`; else drop secondary and bare `(Note N)` rows, then max DOC NM, ties in document order). Findings in `/tmp/opencode/e8e_survey.txt`.
- Done: `eaip.export.chart_frequency`; CTA/CTR/TMA entries now export `frequency` (chart value or `''`), `frequency_eaip` (E8c pick), `frequency_on_chart`, `frequency_verified` (109 checked records in `CHART_VERIFIED_RECORDS`). 259/413 chart-blank; 25 picks move (Cardiff 8, Manchester 6, Channel Islands 5, Prestwick 6).
- Mechanical test edits forced by the changed `frequency`: `test_export_airspace` key set/shape (+3 keys), `test_north_sea_cta_1_frequency` (now blank chart, eaip 128.13), `test_only_gatwick_differs_from_the_old_pick` (compares `frequency_eaip`); `scripts/frequency_check.py` reports eAIP and chart values.
- Result: `uv run python -m unittest discover -s tests` 147/147 OK; 147/147 with sockets/DNS blocked via `/tmp/opencode/no_net_runner.py`. PLAN E8d/E8e ticked.
- Issues: Prestwick unresolved (rule predicts 129.455, unverified); caa-map must handle 259 empty frequency labels; Portsmouth 120.230 is Solent CTA; London/City dual frequency.
- 2026-11-26 (export): added `scripts/export_all.py` + smoke test; regenerated all 8 `out/` JSON files offline; suite 149/149 (also with sockets blocked); no commit.

## 2026-11-28 (E8f)
- Done: ENR-5.1 UAS note at fixture line 16178 (prefix `EGRnU`, n one digit, "unless otherwise stated"); 812 records match, including all 661 `2000 FT AGL`; no manned/only contradiction.
- Done: `export_danger` skips UAS-only records as `uas_only` before the UNL/AUP rule; danger 1035 -> 225, skipped 272 -> 1082 (`uas_only` 812, `As Per AUP / UUP` 227, `UNL` 43); remaining 166 `FT ALT` + 59 `FL`; all 8 `out/` JSON regenerated.
- Result: suite 151/151 OK; offline runner 151/151 OK; PLAN E8f ticked; not committed.
- Issues: 196 non-UAS danger records list UAS as an activity but none restricts the area to UAS, so the note's EGD/EGP/EGR rule keeps them in `danger.json`.

## 2026-11-30 (E10)
- Done: arc sampling at `_arc_points` now interpolates radius from the centre-to-start distance to the centre-to-end distance across the sweep, capped at the published radius; passes through both printed endpoints without make_valid/buffer(0).
- Result: 169/169 tests OK; regenerated all `out/` JSON; 115 boundaries changed, max movement 154.782 m (ESKMEALS); check_polygons 0 bad in ctas/ctrs/tma/danger/atzs (the five self-intersections are gone, SANDRINGHAM HOUSE stays valid).
- Tests: added exact-endpoint and no-self-intersection checks for ABERDEEN CTA 2, CARDIFF CTA 1/5, NEWCASTLE CTA 4, TAY CTA 11 plus cw/ccw synthetic off-radius arcs in `tests/test_boundary.py`.
- Issues: full (uncapped) radius interpolation widened SANDRINGHAM HOUSE past its stated 1.5 NM circle and created a crossing, hence the cap; not committed.

## 2026-11-30 (E11a)
- Done: new `eaip/fetch.py`: `page_urls`/`page_url`/`page_filename` (menu, ENR-2.1, ENR-4.1, ENR-5.1, `AD-2.<ICAO>`; reuses the `eaip/__init__.py` constants), `resolve_date` (default `airac_effective_date()`, explicit non-AIRAC date refused with `ValueError`), and `fetch_pages(...)` with injectable `opener`/`sleep`, 60 s urllib default, identifying User-Agent, one request at a time, 2.0 s delay between live requests, `limit`, `force`.
- Done: cache is `<root>/<YYYY-MM-DD>/` with fixture filenames; atomic `.part` + `os.replace`; a cached file is a hit only if it passes `looks_like_page` (AD 2: own `id="AD-2.ICAO"`, ENR: own `id="ENR-x.y"`). No retries; 403/429 abort immediately; 5 consecutive failures abort; invalid content and HTTP error bodies are never cached. Writes merged `manifest.json` and this run's `fetch_failures.json`.
- Done: new `tests/test_fetch.py` (35 offline tests) covers URLs/dates, fixture-derived validity gate (each fixture passes its own check, fails another's), cache hit/miss/invalid/force, `.part` cleanup, order/delays/limit, 404 continue, 403/429 and 5-failure aborts, timeout/connection failures, no error-body writes, manifest merge, and a test that fails if the real urllib opener is called.
- Result: `uv run python -m unittest discover -s tests` 204/204 OK; also 204/204 with `socket.connect`/`connect_ex`/`create_connection`/`getaddrinfo` blocked. No network, no new dependencies, no existing files changed apart from this log.
- Next: E11b fetch command (`scripts/fetch_eaip.py`) and offline `export_all.py` directory input; menu validity is only "looks like HTML" because no menu fixture exists.
- Issues: `fetch_failures.json` records only the current run (manifest is merged); the menu page check is unverified pending a saved menu fixture.

## 2026-11-30 (E11b)
- Done: `fetch_pages` records a body-read exception (timeout, reset, `IncompleteRead`) as a failure, counts it towards the 5-failure abort, caches nothing and continues; `USER_AGENT` now names `https://github.com/propeller-app/eaip-lib`. New pure `parse_menu_icaos` returns 116 sorted fixture codes (EGKK/EGKR/EGLL/EGKA present, 0 AD-2 links missed) and now backs the menu validity check, which requires at least one ICAO.
- Done: new `scripts/fetch_eaip.py` with `--date`, repeatable `--icao`, `--pages ad2|enr|all`, `--limit`, `--delay` (minimum 1.0), `--force`, `--dry-run`, `--cache-root`; menu first when AD 2 discovery is needed (never with `--icao` or `--pages enr`), then ENR, then sorted AD 2; shared limit/delay, abort stops requests, dry-run writes nothing, exits 0/1/2.
- Result: 223/223 tests OK (`tests.test_fetch` 41, `tests.test_fetch_cli` 13); dry-run `--icao EGKA,EGKK,EGKR` printed 6 pages and wrote nothing.
- Issues: a menu failure counts known ENR pages as not attempted but cannot count undiscovered AD 2 pages; `fetch_failures.json` is written per fetch call, though a menu failure stops the run before any later call.

## 2026-11-30 (E11c)
- Done: `scripts/export_all.py` gained `--date`/`--pages-dir` (mutually exclusive), `--cache-root` and `--out-dir`; it prints the page directory and AD 2 count, warns on a missing/mismatched `manifest.json`, and falls back to fixture ENR pages only when the page directory has none.
- Done: AD 2 page and row failures are isolated per page/row, listed with ICAO in `ad2_failures.json`, and make the CLI exit 1 after all other output is written; invalid boundaries stay reported by name/reason and are never repaired.
- Result: 231/231 tests OK; `--date 2026-11-26` read 3 AD 2 pages (cache holds fewer than 116), 0 AD 2 failures, ctrs 2 / atzs 3; ENR came from fixtures because the cache has no ENR pages; polycheck 0 bad in ctas/ctrs/tma/danger/atzs.
- Next: fetch the remaining 113 AD 2 pages and the three ENR pages into the 2026-11-26 cache before treating the live export as complete; `out-live/` is not gitignored.

## 2026-12-01 (E11d)
- Done: removed the ENR fallback for `--date`/`--pages-dir`; every page now comes from that directory, and a missing required ENR page fails before any output with the page and directory named.
- Done: `out-live/` is gitignored (the edit was already present in the uncommitted work and was kept).
- Result: 232/232 tests OK; the default `scripts/export_all.py` run still reads `tests/fixtures` (2 AD 2 pages, 0 failures) and exits 0.

## 2026-12-01 (E12)
- Done: added `eaip/amendments.py:remove_noncurrent_amendments`; live eAIP amendment markup is `AmdtDeletedAIRAC` (old, hidden by default CSS) and `AmdtInsertedAIRAC` (current). The function drops deleted elements and keeps inserted content/structure, used by ENR 2.1/4.1/5.1, AD 2 and both menu parsers.
- Tests: new `tests/test_amendments.py` (10) covers inline, row, block and each parser path; 242/242 tests OK. Default export unchanged (`out/` byte-identical), 0 AD 2 failures.
- Live export stops in ENR-2.1 on ABERDEEN CTA 3: the live page marks the arc radius/centre as deleted and prints no inserted replacement, leaving "radiuscentred onto" and "--"; not patched. ENR-5.1/4.1 parse with 0 failures.
- Next: decide whether the ABERDEEN CTA 3 live phrase is stale or needs a corrected page; do not guess a radius/centre.
- Issues: `out-live/` was not rewritten by the failed ENR stage; polycheck ran on the previous files (all 0 bad).

## 2026-12-01 (E13)
- Done: ENR-2.1 boundary failures are isolated per record (like AD 2 rows): `export_airspaces` accepts the failed `(name, message)` pairs and skips only those, and `scripts/export_all.py` writes `enr_failures.json` (name, row_id, error, whitespace-collapsed boundary text; empty list when none) and prints each skipped record; other exceptions still abort.
- Tests: new `tests/test_export_enr_failures.py` (8) covers skip/report, non-boundary errors still raising, missing boundary still raising, AD-2 merge, empty file and summary/exit code; 250/250 tests OK.
- Result: default export is byte-identical except the new empty `enr_failures.json`; `--date 2026-11-26 --out-dir out-live` rewrote all files with ctas 382 / ctrs 25 / tma 39 / atzs 106 / danger 226, 0 AD 2 failures and 1 ENR failure (ABERDEEN CTA 3, row 1390); polycheck 0 bad in ctas/ctrs/tma/danger/atzs.
- Investigation: no deleted value left its `sdParams` behind in the 2026-11-26 cache (881 tag+value deletions, 0 value-only/tag-only), so amendment removal creates no new mispair; the 9 pre-existing mispairs are TAIRSPACE_VERTEX and TFUEL, which no ENR value parser reads. Not fixed.
- Next: decide the ABERDEEN CTA 3 stale arc phrase or fetch a corrected page; do not guess a radius/centre.

## 2026-12-01 (E14)
- Done: AD 2.17 CTRs with a number or compass suffix (`CTR 1`, `CTR NORTH`) are now exported with their full printed name; rule derived from all 147 distinct cache names (unambiguous). TMZ, RMZ and flying zones still skipped, so `LONDON CTR TMZ` is not a CTR.
- Done: repeated AD 2.17 rows are exported once only when name, boundary, upper limit, lower limit and class match (ATZ: name/boundary); differing rows raise with the differing fields and both sources, never a guess. `CHANNEL ISLANDS CTR NORTH/SOUTH` are identical on EGJA/EGJB/EGJJ and kept once from EGJA; ENR 2.1 has only `BRIZE NORTON CTR`, no overlap.
- Tests: 10 added in `tests/test_export_ad2.py`; 259/259 OK. Default export `out/` byte-identical (fixtures have no such rows).
- Live 2026-11-26: exit 1 with only ABERDEEN CTA 3 in `enr_failures.json`; ctrs 34 (was 25), atzs 106 unchanged, 9 AD 2.17 rows still skipped (5 RMZ rows, 3 TMZ rows incl. LONDON CTR TMZ, 1 flying zone); ctrs/atzs polygon check 0 problems. `git diff --stat`: export.py +89/-5, test_export_ad2.py +132.

## 2026-12-01 (E15)
- Done: `parse_boundaries` now materialises records and raises `ValueError` (not `BoundaryError`) before parsing when names repeat, naming each duplicate and its row_ids (`None` when missing/None); ENR-2.1 fixture 419/419 unique and the 2026-11-26 cache 420/420 unique.
- Tests: two new tests in `tests/test_boundary.py` (guard before parsing with patched parser; duplicate names in a generator); suite 261/261 OK.
- PLAN: added E10, E11a-d and E12-E15 with commit/test evidence; annotated E8b with post-E8f counts; E5c stays open (AD 2.17 ATZ export done, compass-worded arcs not, no Redhill compass-arc test, legacy lateral classes still imported); checked every Known issues line and recorded the open items.
- Result: default `out/` JSON byte-identical; live 2026-11-26 `out-live/` byte-identical, exit 1 only for ABERDEEN CTA 3.
- Next: decide ABERDEEN CTA 3, compass-worded arcs, E3b and E9. Issues: none new beyond the recorded open items.

## 2026-12-01 (E17)
- Done: AD 2.22 CTR squawks now come only from the Frequency Monitoring Code section found by heading text; amendment markup removed, numbered CTRs share their page code, and two printed codes (7366/7367, 5060/5067) are kept as printed.
- Done: EGLF FARNBOROUGH CTR 1/2 stay blank because the paragraph names only Farnborough CTA 8 and 9; EGJA/EGJB/EGJJ, EGNS, EGPB and EGPK have no FMC heading and stay blank.
- Tests: 8 new AD 2 FMC tests in tests/test_export_ad2.py, plus Gatwick now 7012; suite 269/269 OK. Default out/ changed only Gatwick squawk; live out-live/ changed only CTR squawk fields (26) and exit 1 only for ABERDEEN CTA 3.
- Next: decide the ABERDEEN CTA 3 stale arc phrase or fetch a corrected page; E3b, E5c and E9 remain open.

## 2026-12-01 (VFR source review)
- Done: reviewed and downloaded the NATS VFR database CSV/KML, VFR obstacle XLS, VRP CSV and update form into gitignored `tmp/vfr-review/`; report in `docs/vfr-database-review.md`.
- Finding: the CSV has 671 data sites (483 active: 350 AD, 98 HELI, 35 NAV; 188 disused). 446 active AD/HELI sites and 188 disused sites are on the chart but not in AD 2; the KML is a stale subset (666 placemarks, 5 missing).
- Finding: the obstacle XLS has 10,789 rows (5,788 onshore + 3,400 offshore turbines) and the VRP CSV 404 rows (caa-map's `vrps.json` has 7 missing / 23 stale names). This VFR database has no MATZ rows; MATZ is published in eAIP ENR 2.2 paragraph 2.4 (later extracted by E60).
- Next: decide the caa-map contract (separate `vfr_sites.json` vs merging into `airfields.json`), the NAV MHz/kHz rule and the XLS dependency before writing `eaip/vfr.py`.
- Issues: no code changed, nothing committed. Only `.gitignore` (`/tmp/`) and this report/PROGRESS note were added.

## 2026-12-01 (E18)
- Done: AD 2 CTRs now take their chart frequency from the AD 2.22 FMC listening frequency when that section applies to the CTR, with a commented override table for LONDON/CITY, LONDON, FARNBOROUGH 1/2 and CHANNEL ISLANDS NORTH/SOUTH; `squawk` is the primary code and new `squawk_eaip` keeps the printed pair.
- Gate: 24 pages give one FMC frequency; all are present in their AD 2.18 except LONDON CTR (132.700 absent from EGLL 2.18, overridden blank); CHANNEL ISLANDS NORTH/SOUTH, ISLE OF MAN, SUMBURGH and PRESTWICK have no FMC section (CHANNEL ISLANDS use the 125.205 override found on member pages).
- Tests: 12 new/updated AD 2 frequency and override tests in tests/test_export_ad2.py; suite 279/279 OK. Default out/ changed only LONDON GATWICK CTR frequency/frequency_eaip/frequency_on_chart/frequency_verified/squawk_eaip; live out-live/ changed only CTR frequency/squawk fields (33 records, BRIZE NORTON unchanged), exit 1 only for ABERDEEN CTA 3.
- Issues: caa-map's `format_frequency` cannot format the LONDON/CITY slash pair `125.625/133.455` (ValueError); `cta_ctr_text2` also prints `119.480 0011` without the chart's parentheses. caa-map was read only and not edited.

## 2026-12-01 (E19)
- Gate: LONDON CTR is printed only on EGLL AD 2.17 (not EGLC); EGLL's AD 2.22 section names "the London CTR" and gives 132.700/0012. LONDON/CITY CTR is only on EGLC; EGLC names "London City CTR" (0012), EGLL does not. Only CHANNEL ISLANDS CTR NORTH/SOUTH have >1 member page (EGJA/EGJB/EGJJ) and none has an FMC section, so no page supplied their old 125.205 override. caa-map reads only `frequency` and `squawk` (georeference.py:692,750), not frequency_on_chart/frequency_verified/frequency_eaip/squawk_eaip.
- Done: AD 2 CTRs take FMC frequency/squawk only from a member page whose section names that CTR (first in filename order); no qualifying page => blank. Removed the override table, AD 2.18 check/reports, AD2_CHART_VERIFIED_CTRS/frequency_verified, primary-squawk-only and frequency_on_chart; preserved in ~/caa-map/trial-new/e19-chart-rules.txt. AD 2 CTR fields: frequency_eaip/frequency = "xxx.xxx" string, squawk_eaip, squawk_codes, squawk = squawk_eaip.
- Tests: tests/test_export_ad2.py has 45 tests (override-only tests deleted, shared-attribution tests added first); suite 281/281 OK.
- Result: default out/ only ctrs.json LONDON GATWICK CTR frequency/frequency_eaip float->string, squawk_codes added, frequency_on_chart/verified removed. Live out-live/ only ctrs.json AD 2 CTR frequency/squawk fields (all 33 AD 2 CTRs); ENR files byte-identical, BRIZE unchanged, exit 1 only ABERDEEN CTA 3 (row 1390).
- Next: move chart overrides/verified flags into caa-map; decide ABERDEEN CTA 3; E3b/E5c/E9 open. Issues: CHANNEL ISLANDS and FARNBOROUGH are blank (no qualifying eAIP FMC section); London/City's chart 125.625/133.455 is no longer exported by eaip-lib.

## 2026-12-01 (E25)
- Done: `eaip/vfr.py` takes page HTML and returns `{url, date}` for the VFR database CSV (date from the filename) and the VRP CSV zip (date from the filename, agreeing with the page's Effective From cell), rejecting zero/several matches and any link that is not https on `nats-uk.ead-it.com`. Downloads go to `.cache/vfr-db/<date>/` and `.cache/vrp/<date>/` (VRP zip plus its one CSV), with `.part`+`os.replace`, 2 s between sequential requests, no retries, abort on 403/429 and a per-date `manifest.json` (url, bytes, sha256, fetch time). Validation runs before any write (HTML sniff, exact 70-column VFR header, exactly one plain-named VRP CSV with the 6-column header), so a bad download leaves a good cache untouched; a cache hit needs a matching sha256, `--force` refetches.
- Discovery on the saved pages: VFR `VFR-Database-Unlicensed-Military-and-Foreign-Aerosites-29-Oct-2026.csv` (2026-10-29); VRP `EG_VRP_DS_AREA1_FULL_20260903_CSV.zip` (2026-09-03).
- Tests: 47 offline tests in `tests/test_vfr.py` (fake opener/sleep, hand-made fixtures with invented rows) plus `scripts/fetch_vfr.py` (--dry-run, --only vfr|vrp, --force, exit 0/1/2); full suite 335/335 OK, no network.
- Next: James runs `scripts/fetch_vfr.py` live; parsing/export of either dataset remains a later task.
- Issues: no E25 entry in PLAN.md (task text used instead); `.gitignore` needed two negations so the hand-made HTML fixtures can be committed. Nothing committed; KML and obstacles untouched.

## 2026-12-01 (E26)
- Gate: VFR CSV is UTF-8/CRLF and 774 records = 1 header + 4 region headers + 671 data + 98 blank; VRP CSV is 405 records = 1 header + 404 data. Every data row parses (0 failures), so the 671/404 counts are confirmed.
- Done: `eaip/vfr.py` parses both CSVs into `vfr_sites.json` (all 671 rows, no merging, sorted name/lat/lon; frequency as 3-dp MHz or NAV NDB kHz when unambiguous) and `vrps.json` (404 rows, identical name+coordinates only merged, aerodrome/ICAO cells split in lockstep). `scripts/export_all.py --date` loads the newest cache whose manifest SHA-256 matches and prints the dates used (VFR 2026-10-29, VRP 2026-09-03); a missing cache is reported and exits 1 without stopping other exports. Default export is unchanged.
- Verify: 350 tests OK; default `out/` byte-identical; live `out-live/` only adds `vfr_sites.json`/`vrps.json`, all other files byte-identical, exit 1 only for ABERDEEN CTA 3. VFR: 352 AD / 98 HELI / 35 NAV / 186 blank type, 483 active / 188 disused, 80 MHz + 5 kHz, 586 blank frequencies. VRP: 404 -> 404, 0 merged. Compared with caa-map's 420-entry `vrps.json`: 7 added, 23 removed, 3 moved >100 m; Lewes is present and unchanged.
- Next: caa-map decides whether to consume the new VFR/VRP fields. Issues: no E26 entry in PLAN.md; caa-map not edited; nothing committed.

## 2026-12-01 (E29)
- Done: duplicate-name gate on `out-live/ctas.json` + `out-live/tma.json` found 3 CTA groups / 6 TMA groups (all 2 records); every group differs in vertical band/class/band_index only, and EG-ENR-2.1 prints two separate TAIRSPACE_LAYER blocks, so all are class (a) and nothing was deduped.
- Done: NAV frequency rule in `eaip/vfr.py`: NAV MHz only 108.000-117.975, NAV kHz only an integer 190-1750 with no decimal point, other non-blank NAV values null in both fields and reported; non-NAV keeps 108-137 MHz. Tests added first in `tests/test_vfr.py`; suite 352/352 OK.
- Verify: default `out/` byte-identical; live `out-live/` only `vfr_sites.json` changed, only NAV `frequency_mhz` fields (12 records: Benson, Boscombe Down, Brize Norton, Leeming, Leuchars, Lossiemouth, Marham, Valley, Waddington, Wittering, Woodvale, Yeovilton) and exit 1 only for ABERDEEN CTA 3.
- Next: caa-map decides how to display NAV values outside the new ranges (they are now null). Issues: no E29 entry in PLAN.md; caa-map not edited; nothing committed.

## 2026-12-01 (E30)
- Done: `eaip/vfr.py` adds `frequency_type` ("nav"/"radio"/null) directly after `frequency_khz` for every VFR record: decimal 108.000-117.975 MHz -> nav, decimal 118.000-137.000 MHz -> radio (NAV included), NAV integer 190-1750 -> nav kHz, NAV bare 110/111 -> nav MHz; anything else non-blank stays null and reported, blank is null without a report. `frequency_published` unchanged. Tests added first (7 new, invented rows); existing frequency tests untouched because none checked key order/set.
- Verify: 359 tests OK; default `out/` byte-identical; live `out-live/` only `vfr_sites.json` changed and exit 1 (ABERDEEN CTA 3). Compared with the saved old file: only `frequency_type` added to all 671 records plus `frequency_mhz` restored on the 11 military NAV rows (Benson, Boscombe Down, Brize Norton, Leeming, Leuchars, Lossiemouth, Marham, Valley, Waddington, Wittering, Yeovilton, all radio); Woodvale stays null.
- Counts: AD nav 0/radio 48/null 304; HELI 0/1/97; NAV 23/11/1; blank 0/1/185 (total nav 23, radio 61, null 587). No decimal value outside 108-137 is now null.
- Next: caa-map can use `frequency_type` to decide how to draw NAV radio frequencies. Issues: no E30 entry in PLAN.md; caa-map not edited; nothing committed.

## 2026-12-04 (E40)
- Done: `eaip/vfr.py` adds an `obstacles` dataset (same Resources page, `VFR_Obstacles_YYYY_MM_DD_XLS.zip`, `.cache/obstacles/<date>/`, manifest + SHA-256 + 403/429 abort, single XLS member validated as BIFF8); `scripts/fetch_vfr.py --only obstacles`; `parse_obstacle_row`/`parse_obstacle_rows` are pure-list testable and `read_obstacles_xls` reads sheet `All` only, checking the 22 header names.
- Done: `scripts/export_all.py --date` writes `obstacles.json` (e39 step 6 schema) and `obstacles-meta.json`; missing cache is a warning and no file, as for the other VFR datasets. No filtering/dedupe; malformed rows reported and skipped; Excel dates use `datemode`.
- Verify: 382 tests OK (test-first additions in `tests/test_vfr.py`). Real `tmp/vfr-review/obstacles/VFR_Obstacles_2026_11_26.xls` parsed read-only: 10,789 rows, 0 failures, 2,872 with `Southern`, all 6 negative-ground rows kept.
- Next: caa-map can read `obstacles.json`/`obstacles-meta.json`. Issues: this repo has no `pyproject.toml`/`uv.lock`, so the promised `uv add xlrd` produced no diff; xlrd 2.0.2 was installed offline and added to `requirements.txt`. e39's sample chart list for UK0229G149F says `Sheet 8`, but the row's flag is `Sheet 7`.

## 2026-12-04 (E43b)
- Gate: cached 2026-11-26 ENR 1.6 4.1.6 (after `remove_noncurrent_amendments`) has one table, 28 rows including the header (27 data rows), five columns Unit / Position / Frequency (MHz)/Channel / Service Radius (NM) / Availability/ Remarks; Farnborough sectors are separate rows, East/North have blank radius and hours, Farnborough West prints `See ENR 6-11` as radius and `See paragraph 4.1.7.` in the remarks cell; the only multi-line data cells are two `<br>`-split remarks, and there are no footnotes.
- Done: `eaip/export.py` adds `parse_lars`/`write_lars_file` (one entry per row; unit str, position/frequency/radius/hours lists in page order, empty lists for blank cells; unexplained rows go to failures with row/name/reason). `scripts/export_all.py` treats ENR-1.6 as optional, writes `lars.json` + `lars_failures.json` and prints counts/failures, exits 1 on LARS row failures, and when the page is missing prints that `lars.json` was not written without changing the other outputs or exit code.
- Tests: 13 new invented-data tests in `tests/test_lars.py`; full suite 408/408 OK.
- Verify: `--date 2026-11-26` into a fresh temp dir gives 27 entries, 27 source rows, 0 failures; Bournemouth and the three Farnborough entries match the page; all other output files byte-identical to `out-live` except the timestamped `obstacles-meta.json`.
- Next: caa-map can read `lars.json`/`lars_failures.json`. Issues: no E43b entry in PLAN.md to tick; nothing committed.

## 2026-12-04 (E43c)
- Done: invalid ENR-1.6 (parse `ValueError`) now prints `lars.json: not written` with the reason, still writes every other output (including `ad2_failures.json`, `enr_failures.json` and the VFR/VRP/obstacle files) and exits 1; `lars_error` is added to the `export_all` result and docstrings describe the failure.
- Done: whenever `lars.json` is not produced (page missing or invalid), stale `lars.json` and `lars_failures.json` are removed from the output directory and nothing else is touched; a missing page still leaves the exit code unchanged.
- Tests: 3 new invented-data tests in `tests/test_lars.py`; full suite 411/411 OK.
- Verify: `--date 2026-11-26` into a fresh temp dir gives 27 LARS entries, 0 LARS failures; exit 1 comes from pre-existing VFR row and ENR boundary failures.
- Next: nothing outstanding for E43c. Issues: none; no network used and nothing committed.

## 2026-12-05 (E60)
- Gate: saved ENR 2.2 paragraph 2.4 (AIRAC 2026-11-26) has one table with 8 columns and 27 data rows covering centre, elevation, core radius/limits, two stubs, controlling unit/frequency, hours and remarks. Stub headings are the printed `°T to AD` values (towards the aerodrome), not outbound radials.
- Done: `eaip/fetch.py` adds ENR-2.2 URL/filename/page; new `eaip/enr22.py` parses one record per row and matches ICAO only by exact normalised name against exported airfields/VFR data. `scripts/export_all.py` writes optional `matz_raw.json` + `matz_failures.json`; limits stay as printed, Warton's `See Remark` core is kept as text with null stubs, and non-standard rows (Middle Wallop, Mildenhall, Warton) carry their remarks source.
- Verify: full suite 435/435 OK. Live `--date 2026-11-26` into `/tmp/opencode/e60-out` gives 27 MATZ records, 0 failures, 17 rows with a null stub, 3 non-standard and 1 null ICAO (Ternhill); exit 1 is only ABERDEEN CTA 3 and the Woodvale VFR row as before. Saved page was placed at `.cache/eaip-lib/2026-11-26/EG-ENR-2.2.html`.
- Next: caa-map can consume `matz_raw.json`. Its hand-made Wattisham limits are AGL and match the published ALT limits once the 283 ft elevation is subtracted; caa-map must do that conversion. Issues: none new.

## 2026-12-05 (E60b)
- Done: export_all tests now cover a missing and an unparseable ENR 2.2 page, asserting both `matz_raw.json` and `matz_failures.json` are removed while other output stays.
- Done: only an exact normalised `See Remark` core stays accepted; extra text that is not a core pattern is kept as source text and recorded as a failure. Updated `match_icao` docstring to match its `id`/`icao` handling.
- Verify: `test_enr22.py` 12/12 and `test_export_all.py` 10/10 OK (22 tests). Issues: none; no network used and nothing committed.

## 2026-12-07 (E68a)
- Done: `eaip/enr22.py` parses the ENR 2.2 military ATZ table (36 ATZ rows; 34 circles and 2 multi-arc rows with null centres); `eaip/export.py` and `scripts/export_all.py` write optional `military_atzs.json` + `military_atzs_failures.json`, separate from `atzs.json`. Exact civil-name collisions and row failures are reported; stale files are removed when ENR 2.2 is absent or unparseable.
- Tests: 10 new tests in `tests/test_enr22.py`, including a guarded cached-page check (36 records, Lakenheath 2.5 NM at 52.409444/0.561111, Mildenhall 2.5 NM at 52.361944/0.486389, Barkston Heath 2.0 NM, remarks unchanged); full suite 449/449 OK (439 before).
- Verify: cache-only `--date 2026-11-26` into `/tmp/opencode/e68a-out` gives 36 military ATZs, 0 military failures, 106 civil ATZs and no collisions; exit 1 only for the existing ABERDEEN CTA 3 and Woodvale VFR failures.
- Issues: the page prints the table directly under `ENR-2.2`, not in the 2.4 subsection, so it is located by header text; Portsmouth/Fleetlands and Yeovilton are multi-arc shapes and keep `centre: null` plus printed `lateral_limits`. No network, no commit.

## 2026-12-08 (E76)
- Done: `eaip/fetch.py` adds ENR-5.2, ENR-5.3, ENR-5.5 and ENR-5.6 to `ENR_PAGES`, with URLs, filenames and the existing page-validity check; no parsing. Tests were added/updated first and failed before the change.
- Verify: the cache-only `--date 2026-11-26` export from `.cache/eaip-lib` (which lacks the new pages) still runs and is byte-identical to the run before the change, excluding `obstacles-meta.json`; exit 1 only for the pre-existing ENR boundary and VFR failures.
- Fetch missing: `PYTHONPATH=. uv run python scripts/fetch_eaip.py --date 2026-11-26 --pages enr` (cached pages are skipped, so only the four new pages are requested). Full suite 451/451 OK.
- Issues: no E76 entry in PLAN.md to tick; no network and nothing committed.

## 2026-12-08 (E79)
- Done: `export_danger` now exports upper limit `UNL` as `UNL`; AUP/UUP stays skipped and the `uas_only` rule still runs first. Tests were changed first and failed before the export change. Fixture has 45 UNL records (2 UAS), the cached page has 44 (2 UAS), so the cached danger.json has 42 UNL against 43 on the fixture.
- Verify: full suite 453/453 OK. Cache-only `--date 2026-11-26` into `~/caa-map/trial-new/e79-out` gives 268 danger and 1039 skipped (`uas_only` 812, `As Per AUP / UUP` 227, no UNL); `e68a-out` hashes unchanged. Exit 1 only for the existing ENR boundary and VFR failures.
- Issues: no E79 entry in PLAN.md to tick; caa-map's `danger_upper_limit_label` still raises ValueError on UNL. No network, no commit.

## 2026-12-08 (E83)
- Done: `export_danger` now adds `markers`, a list in the fixed order `suacs`, `suaais`, `preflight`, `si`, derived from each ENR-5.1 record's remarks (`Pre-flight information`, `SI yyyy/nnnn`); empty when none. Tests were added first and failed before the export change.
- Verify: full suite 458/458 OK. Cache-only `--date 2026-11-26` into `~/caa-map/trial-new/e83-out` gives 268 danger records with marker counts suacs 79, suaais 197, preflight 145, si 86 and 29 empty; paper check D124 all four, D136 suaais/preflight/si, D201A suacs/suaais/preflight all match.
- Near-misses: 3-digit-first refs (`SI 907/2018`, `SI 265/2025`, `SI 276/2025 283/2025`), legislation links (`SI: https://...`) and `New SI issued on activation.` are not counted as `si`; no pre-flight wording variants occur.
- Issues: no E83 entry in PLAN.md to tick. No network, no commit.

## 2026-12-08 (E86)
- Done: new `eaip/enr55.py` parses ENR 5.5 into 380 raw records, infers all 12 activity types from the designation, and derives winch/aerotow, winch ceiling, site elevation and VFR ID. `eaip/export.py` writes `aerial_sites.json` plus `aerial_sites_failures.json`; `scripts/export_all.py` treats ENR-5.5 as optional and removes stale aerial files when the page is absent.
- Tests: 24 new tests (22 in `test_enr55.py`, 2 in `test_export_all.py`) use invented HTML only and were written before the code; full suite 482/482 OK.
- Verify: the real 2026-11-26 cache matches every e81 acceptance line (380 records/unique row_ids, type counts, 297 point + 83 circle, upper 188 `-` / 162 FT AGL / 3 FT ALT / 27 FL, lower 191 SFC / 189 `-`, 70 winch rows, Upavon 3000 FT AGL, duplicate names kept). Cache export to `~/caa-map/trial-new/e86-out` gives 380 sites and 0 failures; exit 1 is only the pre-existing ABERDEEN CTA 3 and Woodvale VFR failures.
- Issues: no E86 entry in PLAN.md to tick. No network, no commit.

## 2026-12-08 (E95)
- Done: `parse_military_atzs()` now adds `unit`, `callsign` and `frequency` to every record; `frequency` is a list of printed MHz strings in page order, matching the ENR-1.6 `lars.json` convention. Empty cells stay `None`/`[]`; multiple values in one cell are kept. Existing fields keep their earlier values.
- Tests: one new invented-data test plus assertions in the existing circular-row test; full suite 483/483 OK.
- Verify: cache-only `--date 2026-11-26` into `~/caa-map/trial-new/e95-out` gives 36 military ATZs, 0 failures and no missing new fields. Only `military_atzs.json` changed semantically against `e86-out`; `obstacles-meta.json` differs only in `generated_at`.
- Issues: no E95 entry in PLAN.md to tick. No network, no commit.

## 2026-12-08 (E97)
- Done: new `eaip/enr56.py` parses ENR 5.6 into 19 bird areas (15 circles, 4 polygons) with combined vertical limits, whitespace-tolerant circle/polygon wordings, printed remarks kept, and the pigeon-release airport table skipped. `eaip/export.py` writes `bird_areas.json` plus `bird_areas_failures.json`; `scripts/export_all.py` treats ENR-5.6 as optional and removes stale files when the page is absent.
- Tests: 11 new invented-data tests in `tests/test_enr56.py` written first; full suite 494/494 OK.
- Verify: cache-only `--date 2026-11-26` into `~/caa-map/trial-new/e97-out` gives 19 areas and 0 failures. Against `e95-out` only the two new bird files and `obstacles-meta.json`'s `generated_at` differ; the other 24 files are byte-identical.
- Issues: no E97 entry in PLAN.md to tick. Exit 1 is only the pre-existing ABERDEEN CTA 3 and Woodvale VFR failures. No network, no commit.

## 2026-12-10 (E105)
- Done: new `eaip/enr53.py` parses all 290 ENR 5.3 rows into 12 categories (counts match E94) and `eaip/export.py` exports only the charted HIRTA, GVS and laser categories to `enr53_hazards.json` + `enr53_hazards_failures.json`; `scripts/export_all.py` treats ENR-5.3 as optional and removes stale files when absent.
- Tests: 12 invented-data tests in `tests/test_enr53.py` written first; full suite 506/506 OK (337 s).
- Verify: cache-only `--date 2026-11-26` into `~/caa-map/trial-new/e105-out` gives 94 hazards (38 HIRTA circles, 39 GVS circles + 1 polygon, 16 laser circles) and 1 failure (MOD PORTON DOWN, same-extent EGD127); uncharted categories are not exported.
- Issues: 29 HIRTA circles are below the legend's 0.5 NM threshold and may not be charted; remarks keep the merged ENR 5.3 remarks/hours text; no E105 entry in PLAN.md to tick. No network, no commit.

## 2026-12-10 (E117)
- Done: `eaip/export.py` now gives every `runways[]` entry `true_bearing_deg` (degrees true, null for "-") and `threshold` ({lat,lng} WGS84 decimal, null when absent), and every airfield record a `light_beacon` (null, or `{type: ABN|IBN, location|null, characteristics, hours}`) from AD 2.15. Existing fields are unchanged; `Runway.elevation`'s decimal-THR defect is untouched.
- Tests: exact-dict runway assertions extended and 7 beacon/null tests added in `tests/test_export_airfields.py` (written first); full suite 513/513 OK (249 s).
- Verify: re-reading the real 2026-11-26 cache gives 398 runway rows with 4 null bearings and 4 null thresholds (EGBM 03/21, EGNL 05/23), EGKB 03 25.7 / 21 205.7, EGKK 08L/08R 77.63 and 26L/26R 257.65; beacons 19 ABN, 10 IBN, 87 null, EGBS/EGKR/EGBO match every acceptance line.
- Verify: cache-only `--date 2026-11-26` into `~/caa-map/trial-new/e117-out` writes airfields.json with 116 entries; exit 1 is only ABERDEEN CTA 3, Woodvale VFR and MOD PORTON DOWN.
- Issues: no E117 entry in PLAN.md to tick; narrative hour lines ("As required during AD hours", etc.) stay in characteristics because only HN/H24/HJ-prefixed lines count as hours. No network, no commit.

## 2026-12-10 (E118)
- Done: `eaip/export.py` adds `export_navaids`/`write_navaids_file`, writing `navaids.json` (NDB + DME-only ENR-4.1 rows) with id, name, type, location, frequency {value, unit}, channel, paired_frequency_mhz, elevation_ft, hours, remarks and source "ENR-4.1"; `vors.json`/`vors_skipped.json` are untouched. `navaids_skipped.json` is written only when a row cannot be exported (missing frequency/channel or a non-FT/non-MHz unit) and a stale copy is removed otherwise. `scripts/export_all.py` calls it next to the vors export.
- Tests: 20 new invented-data/fixture tests in `tests/test_export_navaids.py` (written first); full suite 533/533 OK (252 s).
- Verify: cache-only `--date 2026-11-26` into `~/caa-map/trial-new/e118-out` gives 2 NDB (HEN 433.500 kHz at 51.759742/-0.790292, WOD 352.000 kHz) and 31 DME, all with a channel, 30 with a paired frequency (LON none), BKY 109Y/116.25, 0 skipped. `vors.json` and `vors_skipped.json` md5-identical to `e117-out`; only `navaids.json` and `obstacles-meta.json`'s generated_at differ across the 30 shared files. Exit 1 is only ABERDEEN CTA 3, Woodvale VFR and MOD PORTON DOWN.
- Issues: no E118 entry in PLAN.md to tick; NDB `frequency.value` is the printed string ("433.500") to keep trailing zeros, so it is not numeric. No network, no commit.

## 2026-12-11 (E119)
- Done: `eaip/export.py` adds `export_aerodrome_navaids`/`write_aerodrome_navaids_file`, writing `aerodrome_navaids.json` from the AD 2.19 NDB rows with id, name, type "NDB", aerodrome, location, frequency {value printed string, unit "kHz"}, hours, remarks and source "AD-2.19"; `aerodrome_navaids_skipped.json` is written only when a row cannot be exported. `scripts/export_all.py` calls it after the ENR-4.1 navaids export.
- Tests: 14 new tests in `tests/test_export_aerodrome_navaids.py` (written first), using the printed EGAC/EGLL rows; full suite 547/547 OK (282 s).
- Verify: cache-only `--date 2026-11-26` into `~/caa-map/trial-new/e119-out` gives 59 NDBs on 53 aerodromes, every one with a kHz frequency and a location, 0 skipped; EGAC HB 420.000 kHz. AD 2.19's other rows are not exported: ILS/LOC 84, ILS/GP 81, ILS/DME 45, DME 49, VOR/DME 71, VOR 1, TACAN 0, other 0, all 390 with coordinates.
- Verify: `navaids.json`, `vors.json` and `vors_skipped.json` are byte-identical to `e118-out`; only `obstacles-meta.json`'s generated_at differs across shared files, and `aerodrome_navaids.json` is new. Exit 1 is only ABERDEEN CTA 3, Woodvale VFR and MOD PORTON DOWN.
- Issues: no E119 entry in PLAN.md to tick. AD 2.19 prints no NDB name, so `name` repeats the ident. No network, no commit.

## 2026-12-12 (E128)
- Done: `Runway.elevation` now parses the eAIP's decimal `THR <number> FT` (all 396 cached THR values have one decimal place) and still returns an `int` in feet, rounding halves up; missing THR stays `None`. Type and units are unchanged.
- Tests: new `tests/test_runway.py` (6 invented-data tests, written first); full suite 553/553 OK (285 s).
- Verify: cache-only `--date 2026-11-26` to `~/caa-map/trial-new/e128-out/{before,after}`; all 31 data files are byte-identical, only `obstacles-meta.json`'s `generated_at` differs. `Runway.elevation` is not consumed by any export, so `airfields.json` has no runway-elevation field to change; exit 1 is only ABERDEEN CTA 3, Woodvale VFR and MOD PORTON DOWN.
- Issues: keeping the printed decimal would change the public type from `int` to `float`, so whole-foot rounding was used instead; exporting runway threshold elevation to `airfields.json` would be a separate task. No E128 entry in PLAN.md. No network, no commit.

## 2026-12-12 (E133)
- Done: ENR-5.3 `Same extent as <target>` records now copy the target's geometry. The ENR-5.3 export receives the parsed ENR-5.1 boundaries keyed by ident and name; MOD PORTON DOWN now uses EGD127's 8-point polygon instead of failing. Missing targets, parse failures and cycles still fail. ENR-5.3 has no other same-extent records.
- Tests: 4 new invented-data tests in `tests/test_enr53.py` (written first; 3 errors/1 failure before); full suite 557/557 OK (284 s).
- Verify: cache-only `--date 2026-11-26` to `~/caa-map/trial-new/e133-out/{before,after}`; 29 files byte-identical, `obstacles-meta.json` differs only in `generated_at`, `enr53_hazards.json` gains MOD PORTON DOWN (94 -> 95), `enr53_hazards_failures.json` loses it (1 -> 0). Exit 1 now only Woodvale and ABERDEEN CTA 3.
- Issues: Woodvale VFR `121` is left failing: the source NAV row has FREQ `121`, but there is no cached AD 2 EGOW page and cached ENR-5.5/2.2 print Woodvale Radio channel 121.005, contradicting 121.000. No E133 entry in PLAN.md. No network, no commit.



## 2026-12-12 (E136)
- Done: audited every ABN/IBN mention in the 116 cached AD 2 pages against the E117 beacon extraction. 29 beacons (19 ABN, 10 IBN) all extracted; 78 cells print "-" and 9 pages print an empty AD 2.15 table. No misses and no wrong inclusions, so no code or test change was made.
- Verify: "not available"/"U/S"/"unserviceable" in AD 2.15 belong to taxiway/secondary-power rows (EGKA, EGPO, EGSH), never a beacon row; obstacle/hazard beacons (EGHA 2.10/2.20, EGKK 2.20) and RTILS are correctly not beacons. Full suite 557/557 OK (279 s).
- Verify: cache-only `--date 2026-11-26` to `~/caa-map/trial-new/e136-out/{before,after}`; no record changed (only `obstacles-meta.json` `generated_at`), `airfields.json` has the same 29 beacons with hours only on EGHI/EGKR/EGNO. Exit 1 is only ABERDEEN CTA 3 and Woodvale VFR.
- Issues: EGAE/EGBJ/EGBP narrative hour lines stay in characteristics (known narrow E117 rule); EGBN prints no beacon coordinate; EGKH's `<br/>` join drops a space in characteristics. All judgement calls, reported in `~/caa-map/trial-new/e136.txt`, none changed. No E136 entry in PLAN.md. No network, no commit.

## 2026-12-13 (E140)
- Done: added ENR-3.1, ENR-3.2 and ENR-4.4 to `eaip.fetch.ENR_PAGES`, with URL constants and `page_url` entries. ENR 4.4 is the menu's name-code designators for significant points; ENR 3.1/3.2 are the conventional/area-navigation route tables expected to carry their coordinates. No parser or export; VRPs untouched.
- Tests: tests written first in `tests/test_fetch.py` and `tests/test_fetch_cli.py` (new page URLs/filenames/validity gate and CLI planning); full suite 558/558 OK (287 s).
- Verify: cache-only `--date 2026-11-26 --dry-run --pages enr` reports 9 cached and would fetch the 3 new pages only. No network, no commit.
- Issues: ENR-3.3 OTHER ROUTES and ENR-3.4 EN-ROUTE HOLDING were considered but not added; ENR-3.3 may list further route points, so add it only if the parser finds points missing. No E140 entry in PLAN.md.

## 2026-12-18 (L7)
- Done: `eaip/export.py` adds the 49 AD 2.19 DME rows after the unchanged 59 NDBs in `aerodrome_navaids.json` (108 total, 0 skipped; NDBs byte-identical to `e119-out`/`l5-out`). DME keys are id, name, type "DME", aerodrome, location, channel (printed string), paired_frequency {value printed string, unit "MHz"}, hours, remarks, source; ILS/LOC 84, ILS/GP 81, ILS/DME 45, VOR/DME 71, VOR 1 rows stay ignored (TACAN 0). `write_aerodrome_navaids_file(..., enr41_html=None)` parses ENR-4.1; `scripts/export_all.py` passes its ENR-4.1 document. GAM (EGNE) and NEW (EGNT) match ENR-4.1 ident+coordinates and carry `duplicate_of_enr41: true` (retained); no other DME is flagged.
- Tests: 10 new invented-data tests in `tests/test_export_aerodrome_navaids.py` (written first; 4 failures/7 errors before), fixture expectations updated in `tests/test_export_aerodrome_navaids.py`/`tests/test_export_all.py`; targeted 56 tests OK; full suite 569/569 OK (320.8 s).
- Verify: cache-only `--date 2026-11-26` to `~/caa-map/trial-new/l7-out`; exit 1 is only Woodvale VFR and ABERDEEN CTA 3; all 33 shared files match `l5-out` except 2 changed: `aerodrome_navaids.json` (59 -> 108) and `obstacles-meta.json` (only `generated_at`). All 49 DME rows print both a channel and paired VHF MHz frequency (none null); 1 null remark (EGCC IMC `-`). Details in `~/caa-map/trial-new/l7.txt`.
- Issues: printed DME elevation (all 49 `NNN FT`) is not exported because the record field list has no elevation; DME remarks keep the parser's cell text where `<br/>` lines run together without spaces (same as NDBs). No network, no commit.

## 2026-12-20 (plan update)
- Done: updated `PLAN.md` state to 2026-12-20 (569 tests; L5 and L7 ticked with commit 9f47b95, 2026-12-18, pushed); `aerodrome_navaids.json` 108 records (59 NDB + 49 DME), `fir_uir.json` 4 records, GAM/NEW the only ENR-4.1 duplicates.
- Verify: docs only; no network, no export, no tests run.
- Issues: removed the stale caa-map data-lag bullet; added known issues for unexported DME elevations (all 49 rows print `NNN FT`) and DME remark lines joining without spaces. Detail in `~/caa-map/trial-new/plan-update-1220.txt`.

## 2026-12-20 (L4)
- Done: `eaip/enr21.py` adds strict `tmz_rmz_flags(name, remarks)` (exact printed `Class E + TMZ (Transponder Mandatory Zone)`, `<name> is a TMZ ...`, `Within the lateral boundaries of <name> ... is a TMZ ...`, plus RMZ analogues; loose `contains/adjacent` forms excluded). `eaip/export.py` adds `tmz`/`rmz` booleans to CTA/TMA entries and exports AD 2.17 TMZ/RMZ rows to new `tmz_rmz.json` + `tmz_rmz_failures.json` with name, limits, class, FMC frequency, remarks, boundary/prose and source.
- Tests: new `tests/test_tmz_rmz.py` (13 invented/fixture tests written first) and updated `tests/test_export_airspace.py` key checks; targeted 71 OK; full suite 582/582 OK (359.7 s).
- Verify: cache-only `--date 2026-11-26` to `~/caa-map/trial-new/l4-out` exits 1 only for Woodvale VFR `121` and ABERDEEN CTA 3; 27 ENR remark matches / 32 flagged entries (22 CTA, 10 TMA bands); 8 raw AD 2.17 TMZ/RMZ rows (3 TMZ, 5 RMZ incl. duplicate LAND'S END RMZ) dedupe to 7 records (3 TMZ, 4 RMZ; 6 shapes, 1 prose-only); all 30 shared files md5-match l7-out except `ctas.json`/`tma.json` (new flags only) and `obstacles-meta.json` (`generated_at`).
- Issues: AD 2.17 has no frequency column, so `frequency` reuses the page AD 2.22 FMC listening frequency (blank for LAND'S END RMZ); LAND'S END RMZ prose contains `(STM NDB)` in the arc centre and fails existing `parse_ad2_boundary` (kept as `boundary: null` + `boundary_text` and reported, not guessed). Cache has 9 skipped AD 2.17 rows (8 TMZ/RMZ + flying zone), not 14; `skipped_airspaces.json` deliberately kept byte-identical. No network, no commit.

## 2026-12-24 (L3)
- Done: new `eaip/enr52.py` parses the ENR-5.2 3-column table with ENR-5.1 helpers and categories AIAA/ATA and the other 79 rows; `eaip/export.py` exports only AIAA/ATA to `aiaa_ata.json` + `aiaa_ata_failures.json` with name, limits, frequency list, closed boundary, approximations/exclusions and source, reporting parse/geometry/limit failures in the sidecar. Optional ENR-5.2 wiring added to `scripts/export_all.py`; the remaining 79 categories are deliberately not exported pending chart-visibility decisions.
- Tests: new `tests/test_enr52.py` (12 invented-data tests written first); full suite 594/594 OK (304.1 s).
- Verify: cache-only `--date 2026-11-26` to temp dir: 93 rows, 0 parse failures, 14 AIAA/ATA records exported (9 AIAA + 5 ATA), 0 export failures; all 35 pre-existing files byte-identical except `obstacles-meta.json` (`generated_at` only); exit 1 unchanged. Cached counts for the other 79: MTA 12, TRA 11, TRAG 29, AARA 15, ARA 2, NSGA 8, ASAC 1, navigational flying training 1.
- Issues: page has no frequency field, so `frequency` is the list of printed `NNN.NNN` MHz values from remarks (8 rows have values; 6 rows blank -> `[]`); AIAA SHAWBURY's "but excluding Controlled Airspace" is kept as exclusion text without subtracting; AIAA THE WASH AREA and AIAA VALE OF YORK use coast-chord approximations. Detail in `~/caa-map/trial-new/l3.txt`.

## 2026-12-25 (L1)
- Done: `eaip/__init__.py` replaces the per-day release probe with `airac_effective_date`/`next_airac_date`; one confirming GET checks whether the upcoming cycle is published (200 -> upcoming), otherwise returns the current effective cycle. Failed confirmation (non-200 or client/timeout error) falls back to the effective cycle with no retry; `eaip_date` override skips discovery.
- Tests: 8 mocked-request tests added first in `tests/test_airac.py` (before/of/after cycle boundary, year end, override, failed confirmation; one request asserted); full suite 602/602 OK (327.2 s). PLAN L1 ticked.
- Issues: no network/live run; early publication timing of the upcoming cycle is unverified. Detail in `~/caa-map/trial-new/l1.txt`.
- L1 follow-up: `__get_current_version` now returns `airac_effective_date(today)` directly with no HTTP request or confirmation code; removed `EAIP_INDEX_URL` and confirmation-only handling; `eaip_date` override unchanged. Tests updated first to assert zero HTTP calls around the 2026-11-26 boundary and year end; full suite 599/599 OK (329.1 s).

## 2026-12-26 (L13)
- Done: `eaip/enr41.py:_parse_type` joins a printed type that continues on following lines starting with `/` (`VOR` + `/DME` -> `VOR/DME`); row-id mismatch and unknown-type checks stay strict. Tests first in `tests/test_enr41.py` (split VOR/DME, unsplit VOR/DME, plain VOR, genuine mismatch raises); targeted 19/19, full suite 603/603 OK (312.0 s).
- Verify: cache-only export `--date 2026-12-24` to a temp dir ran to the end (exit 1): all 54 ENR-4.1 rows parse with ADN `VOR/DME`, 0 ENR failures; failure is Woodvale VFR row 546, sidecar entries are 1 `tmz_rmz_failures` (LAND'S END RMZ EGHC), 11 `skipped_airspaces`, 33 `vors_skipped`, 1193 `danger_skipped`; detail in `~/caa-map/trial-new/l13.txt`.
- Issues: Woodvale VFR `121` and LAND'S END RMZ boundary parse remain open (documented); no network, no commit.

## 2026-12-27 (L14)
- Done: `eaip/export.py:_ad2_limits` collapses newlines before matching and stops upper/lower captures at the next limit/class label, fixing 2026-12-24 EGGW `LONDON LUTON CTR` upper_limit `3500` -> `3500 FT ALT` (unit was printed on separate lines, not dropped by NATS); `scripts/export_all.py` sets `airfields.json` source to `UK eAIP AIRAC 2026-12-24` for `--date 2026-12-24` (manifest date for `--pages-dir`, fixture fallback retained).
- Tests: 2 invented tests written first (multiline AD 2.17 limits in `tests/test_export_ad2.py`; dated source via `main()` in `tests/test_export_airfields.py`); targeted 94/94 OK; full suite 605/605 OK (326.1 s).
- Verify: cache-only `--date 2026-12-24` to `/tmp/opencode/l14-out.R5U0Zl` (exit 1 only Woodvale VFR `121`); vs L13 export only `ctrs.json` LONDON LUTON CTR upper_limit, all 116 `airfields.json` sources, and `obstacles-meta.json` `generated_at` changed; no other scalar bare-number limits; structured numeric values in aerial_sites/bird_areas/enr53_hazards all carry `uom` (290, 0 missing). Detail in `~/caa-map/trial-new/l14.txt`.
- Issues: none new; Woodvale VFR and LAND'S END RMZ remain open; no network, no commit.

## 2026-12-27 (GAP1)
- Done: evidence-based gap analysis and docs-only update across PLAN.md, docs/OVERVIEW.md, AGENTS.md and this file; gap table and James's questions written to `~/caa-map/trial-new/gap1.txt`. No code, tests, data, cache, network or exports run.
- PLAN: state updated to 2026-12-27 (HEAD ff7acbe, 605 tests, 37 JSON export files: 23 data/meta + 14 sidecars, 2026-12-24 cache); known issues corrected (ABERDEEN CTA 3 restored, LAND'S END RMZ failure added, danger_skipped 1,193 = 227 AUP/UUP + 966 uas_only, ENR 5.2 AIAA/ATA 14 exported + 79 unexported, ENR 5.3 96 = HIRTA 38/GVS 40/laser 18, 268 of 422 blank frequencies, L1/E3b settled, exclusions verified); added L15 (ENR 5.2 remaining 79 rows) and L16 (export/airfield defects); E3b ticked via L1; L10/L11 reworded; open task order added.
- Docs: OVERVIEW refreshed (current parsers/scripts/export CLI, 605 offline tests, zero-request AIRAC discovery, get_airfields_icao await fixed, cache facts); AGENTS command section updated with offline export command.
- Issues: Woodvale VFR `121` and LAND'S END RMZ `(STM NDB)` remain open; no new issues.

## 2026-12-29 (L17)
- Done: added `eaip/enr618.py` for ENR 6-18: pairs printed latitude/longitude labels, extracts dotted ASR paths (22) and FIR paths (69) from the vector PDF (`dedupe_chars(tolerance=1)`), fits a Lambert conformal conic projection (initial linear label fit then robust 80% vertex refit; cone constant 0.85294, median error 0.321 NM, worst 7.109 NM), closes ASR edges along nearest dotted/FIR linework within 4 px, and exports 21 regions with one label point each, 223 shared boundary segments (`dotted` 223 / `fir` 0), 1 gap, and chart date `05 SEP 25`.
- Done: fetch integration adds the `ENR-6` chart index and dynamically resolves the `ENR-6-18` PDF href; cache filenames are `EG-ENR-6.html` / `EG-ENR-6-18.pdf`, PDFs are validated by `%PDF-` header, and `manifest.json` records the resolved graphics URL.
- Done: `scripts/export_all.py` writes `asr.json` when `EG-ENR-6-18.pdf` is present, reports `asr_error` and removes stale output otherwise; `requirements.txt` now lists `pdfplumber`, `pillow` and `shapely`; new `tests/test_enr618.py` plus chart fetch cases in `tests/test_fetch_cli.py` cover dynamic links, coordinate pairing, projection round-trip, topology/FIR closure/gaps and fetch caching.
- Result: chart export produced 21 regions (20 polygon faces and SCOTTISH with a label point and no guessed polygon), 223 shared dotted segments, 0 FIR segments (no dotted edge needed a FIR closure) and 1 gap; 73 coordinate pairs paired, 52 within 1 NM; all 21 outliers >1 NM are listed in `~/caa-map/trial-new/l17.txt`, with `493400N 0042722W` at 5.83 NM on Brest FIR path C672 (0.28 px) but 6.14 px from the nearest dotted ASR vertex; overlay at `~/caa-map/trial-new/l17-overlay.png`; full suite 626/626 OK with `uv run python -m unittest discover -s tests` (323.951 s).
- Issues: the chart prints 20 bold ASR names; `SCOTTISH` uses the small `Scottish TMA` word only as a location hint, and BELFAST/SCOTTISH fall in the same dotted/FIR face, so separating them would need CTA/TMA-only `C776.0` linework; this is exported as a `cta_tma_only_edge` gap rather than guessed or duplicated. ENR 1.7 is not cached, so the 21-name list cannot be re-verified offline.

## 2026-12-30 (L17b)
- Done: corrected ENR 1.7 to exactly 20 ASRs (codes 01-21, no code 06), removed `SCOTTISH`/hint/fallback/gap; export requires all 20 bold names and yields 20 valid closed polygons with 0 gaps (BELFAST closed, 79 encoded ring points); stale `Scottish TMA` word is ignored.
- Done: 18 closing connectors emitted with `source="connector"`, length NM, adjacent regions and `over_3_nm`/`flag` (only #5 PORTLAND-CHATHAM at 3.292 NM flagged); shared segments are 212 dotted + 11 connector + 0 fir; replaced straight BELFAST outer connector #10 with a 0.377 NM snap plus FIR C675 2.211 NM path (top-level `fir_edges`).
- Done: all six >3 NM outliers classified as FIR/CTA annotations with nearest FIR/CTA path evidence; `fit.coordinate_pairing` confirms 73 pairs from 73 lat/75 lon runs, 0 ambiguous longitude candidates (2 unpaired longitudes are split duplicate-glyph labels), so no wrong pairing moves a boundary point.
- Tests/output: tests first in `tests/test_enr618.py` (28 tests); full suite `uv run python -m unittest discover -s tests` 633/633 OK (345.610 s); regenerated `out/asr.json`, `~/caa-map/trial-new/l17-overlay.png` (connectors blue, >3 NM orange, FIR outer edge teal) and log `~/caa-map/trial-new/l17b.txt`.
- Issues: one unlabelled 1.237 px² sliver remains at the central Scotland connector junction (not an ASR, not exported); no other unresolved issues, no network, no commit.

## 2026-12-30 (L18)
- Done: `eaip/export.py` adds `activated_by_notam` boolean to every ENR-5.1 `danger.json` entry and `danger_skipped.json` entry; true only when an activation text explicitly prints `activated by NOTAM` (case-insensitive, including scheduled `... and as activated by NOTAM`), never inferred from AUP/UUP, schedules, J Series NOTAM or `See above.`.
- Tests: 2 invented-data tests added first in `tests/test_export_danger_vors.py` (strict phrase variants, non-inference, fixture/skipped counts); targeted 26/26 OK; full suite 635/635 OK (343.228 s).
- Counts: cached 2026-12-24 ENR-5.1 has 1,461 areas; 205 explicitly NOTAM-activated (201 Danger, 4 Restricted, 0 Prohibited), 1,256 false. All 205 are among the 268 exported areas (205 true / 63 false); all 1,193 skipped are false.
- Issues: cached page also has 4 `See above.` and 4 J-Series-only records; left false because the explicit phrase is absent; no network, no commit.

## 2026-12-30 (L6)
- Done: `eaip/export.py` exports parsed `boundary` geometry on each FMC record (coordinate/arc shapes, typographic dashes, trailing non-boundary prose ignored) and appends explicit `boundary failed to parse: ...` entries to `fmc_failures.json` while keeping original prose in `text`; unclosed or point-radius-only prose is not guessed.
- Tests: 5 invented-data tests added first in `tests/test_export_fmcs.py` (closed polygon, unicode dash/trailing prose, arc, unclosed failure, radius prose failure) and Gatwick fixture boundary parsed; targeted 26/26 OK; full suite 640/640 OK (342.178 s).
- Counts: cached 2026-12-24 AD 2 pages yield 30 FMC records, 28 with parsed closed boundaries and 2 explicit failures (EGNT 3737 unclosed vertex list; EGSH 7350 `within a 20 NM radius` with no printed centre).
- Verify: cache-only `--date 2026-12-24` to `../trial-new/l6-out` reports `fmcs.json: 30 entries`, `fmc_failures.json: 2 failures` (EGNT 3737 unclosed, EGSH 7350 no coordinate boundary), 28 with parsed closed boundaries (7 with arcs), exit 1 includes those plus Woodvale VFR.
- Issues: chart `squawk` on ENR CTA/TMA stays empty (ENR-2.1 has no printed SSR code); no network, no commit.

## 2026-12-30 (L9)
- Done: `eaip/export.py:link_heliport_overlaps` links ENR-5.5 `hospital` point sites to VFR `HELI` sites when coordinates are within 0.1 NM and the distinctive name tokens (generic HOSPITAL/HELICOPTER/LANDING/SITE/HELIPAD/HELIPORT words removed) are a subset in either direction; strict one-to-one matches get the same `dedupe_key` (`heliport:<short name>:<midpoint lat>,<midpoint lng>`) on copies of both records, leaving all records present. `scripts/export_all.py` applies it after both exports and rewrites both files.
- Tests: 5 invented tests added first in `tests/test_enr55.py` plus one `export_all` cache/output integration test in `tests/test_vfr.py`; targeted 125/125 OK; full suite 645/645 OK (352.284 s).
- Match report (cached 2026-12-24 ENR 5.5 + 2026-10-29 VFR CSV): 60 hospital aerial sites and 98 VFR HELI sites retained; 2 links: BRISTOL SOUTHMEAD ... (row 15816, H7) <-> Southmead Hospital at 0.00414 NM (`heliport:SOUTHMEAD:51.49364,-2.59252`) and YSBYTY GWYNEDD ... (row 15856, H47) <-> Ysbyty Gwynedd at 0.008357 NM (`heliport:YSBYTY GWYNEDD:53.20868,-4.15718`).
- Verify: cache-only `--date 2026-12-24` to `../trial-new/l9-out` wrote 380 aerial sites (60 hospital) and 671 VFR sites (98 HELI) with 2 shared dedupe keys in both files; exit 1 unchanged (Woodvale plus the 2 L6 FMC boundary failures).
- Issues: names differ by town prefix/generic suffix so exact name or exact coordinate equality alone would find 0 links; matching is deliberately strict with a one-to-one rule to avoid guessing. No network, no commit.

## 2026-12-30 (L10)
- Done: documented both remaining failures permanently; neither has a newer cached source, so no parser/export code was changed. Added tests pinning both exact failure reasons (`tests/test_vfr.py`, `tests/test_tmz_rmz.py`).
- Woodvale VFR row 546: cached 2026-10-29 CSV prints NAV FREQ `121`; this is neither an unambiguous MHz nor NAV kHz value, so `frequency_*` stay null and row 546 is reported on stderr/log as `frequency '121' is not an unambiguous MHz or NAV kHz value`. Both 2026-11-26 and 2026-12-24 ENR-5.5/2.2 caches print Woodvale Radio/Information 121.005 and Tower 119.750, and no EGOW AD 2 page is cached; 121.005 would be a guess.
- LAND'S END RMZ (EGHC): AD 2.17 prints the arc centre as `495451N 0061728W (STM NDB)`; `(STM NDB)` is rejected as an unparsed fragment, so `boundary` stays null, `boundary_text` is kept, and `tmz_rmz_failures.json` stays 1. Both 2026-11-26 and 2026-12-24 AD 2 pages have the same text; no newer source is cached, and no radius or centre is guessed.
- Tests: 2 new pinning tests (exact VFR row failure reason; exact `tmz_rmz_failures.json` entry); targeted 2/2 OK; full suite 647/647 OK (351.331 s). No network, no commit.
- Verify: cache-only `--date 2026-12-24` to `../trial-new/l10-out` exits 1 with `skipped Woodvale (row 546): frequency '121' is not an unambiguous MHz or NAV kHz value` on stderr/log; `tmz_rmz_failures.json` has 1 entry (LAND'S END RMZ EGHC, exact `(STM NDB)` fragment reason), `vfr_sites.json` 671, `aerial_sites.json` 380, `fmc_failures.json` 2; all shared outputs match `l9-out` except `obstacles-meta.json` `generated_at`.

## 2026-12-30 (L10b)
- Done: `eaip/airspace/boundary.py` and `eaip/enr51.py` accept one bracketed navaid name straight after an arc or circle centre's coordinates (for example `(STM NDB)`), using only the printed centre digits; unbracketed, extra, unclosed or empty text still raises `BoundaryError`. Updated the L10 pinning test to assert the EGHC RMZ now exports a closed boundary and empty `tmz_rmz_failures`, plus invented arc/circle label and rejection tests.
- Tests: invented tests added first (red 1 failure + 3 errors), targeted 59/59 OK; full suite 651/651 OK (588.017 s, run with `timeout 600` from the repo after a temp-cwd attempt hit the timeout in `test_vfr`).
- Verify: cache-only `--date 2026-12-24` to `../trial-new/l10b-out` exits 1 (EGNT/EGSH FMC boundaries and Woodvale VFR); `tmz_rmz_failures.json` 0; vs `l10-out` only `tmz_rmz.json` (LAND'S END RMZ boundary None -> closed 67 points), `tmz_rmz_failures.json` (1 -> 0), and `obstacles-meta.json` `generated_at` changed; all other files byte-identical.
- Issues: Woodvale VFR `121` remains the documented permanent failure; detail in `~/caa-map/trial-new/l10b.txt`, no network, no commit.

## 2026-12-30 (L17d)
- Done: `eaip/enr618.py` extracts the 0.5 pt solid PDF graticule (15 parallels 49-63N, 19 meridians -12..+6E, duplicate path deduped -> 271 intersections), fits Airy 1830 TM (`scale_pt_per_m=5.6660216326e-4`, `lon0=-1.98898018`, `x0=375.643330`, `y0=4048.73784`; RMS 0.230 pt < 0.3, max 1.210 pt), and `_point_to_latlon` uses inverse TM only; printed pairs are QC-only (median line error 0.052 NM, worst 3.374 NM; median label-bbox offset 13.276 NM).
- Tests: invented graticule extraction/label/dedupe, TM round-trip/reference point, QC-only pairs and RMS > 0.3 pt failure tests written first in `tests/test_enr618.py`; targeted 32/32 OK; full suite 655/655 OK (474.888 s).
- Output: `../trial-new/l17d-asr.json` from `../trial-new/enr6-18.pdf`: 20 regions, 223 segments, 18 connectors, 1 fir edge, 0 gaps; region polygon points moved median 0.124 NM / max 2.594 NM (labels median 0.297 / max 1.387 NM); detail in `../trial-new/l17d.txt` and patch `../trial-new/l17d.patch`.
- Issues: no FIR snapping added; fitted projection parameters come from PDF graticule (not hard-coded); one QC label remains 3.374 NM from nearest line; no network, no commit.

## 2026-12-31 (L19)
- Done: `eaip/fetch.py` adds `parse_published_dates`/`classify_published_dates`/`list_published_dates`; `scripts/fetch_eaip.py --list-dates` prints a JSON array only, with each listed date's `date`, `status` (current/future/past from latest listed date on/before today), `cached`, `source_url`, `publication_url` and `url_pattern_ok`/`url_pattern_error`. No calculated AIRAC dates are added; a missing/unusable listing exits 2 with a clear stderr message and no stdout.
- Network discovery: exactly 5 GETs to the allowed host (Publications index 404, htmlAIP 404, portal 200, `/web/guest/aip-products1` 200, current publication index frameset 200); no page listing published effective dates was found on `www.aurora.nats.co.uk` (the AIP Products page points to an off-host `10-year-AIRAC.pdf`, not fetched). Trimmed fixtures saved; default `PUBLICATIONS_URL` currently 404s, so live `--list-dates` fails cleanly rather than inventing dates.
- Tests/verify: 13 invented/trimmed offline tests written first in `tests/test_fetch_dates.py`; targeted fetch/fetch_cli/fetch_dates 74/74 OK; full suite 668/668 OK (416.871 s). URL pattern check validates menu/ENR/AD-2 URLs for supported AIRAC dates and reports non-AIRAC dates or nonstandard listing links.
- Issues: no usable eAIP publication-date listing page was found on the allowed host within the 5-GET budget; follow-up needs an agreed listing URL/extra request. Detail in `~/caa-map/trial-new/l19.txt`.

## 2027-01-01 (L19b)
- Done: `PUBLICATIONS_URL` now points to the NATS AIP listing page (`nats-uk.ead-it.com/cms-nats/opencms/en/Publications/AIP/`); `parse_published_dates` takes dates only from `htmlAIP/Publications/YYYY-MM-DD-AIRAC/` publication links (ignoring the schedule link and explanatory example links, with legacy text parsing only as fallback), and the L19 JSON output format is unchanged.
- Network/tests: 2 GETs total in phase 1 (listing discovery plus one live `--list-dates`); trimmed fixture saved as `tests/fixtures/eaip-publications-listing-trimmed.html`; tests added first in `tests/test_fetch_dates.py`; full suite 671/671 OK (521.489 s).
- Live verify: `--list-dates` returned 2027-02-18 future (downloadable), 2027-01-21 future (downloadable) and 2026-12-24 current (cached), all `url_pattern_ok: true`.
- Issues: none; detail in `~/caa-map/trial-new/l19b.txt`.

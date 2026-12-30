# eaip-lib plan

Goal: extract everything caa-map needs from the NATS eAIP and export it as JSON in caa-map's schema
(see ../PLAN.md data contract). Tasks are small and independent. One per session.
Fixtures are saved eAIP pages in tests/fixtures/. The human saves them; never fetch from the network.

State at 2026-12-27: HEAD ff7acbe (L14; working tree clean). `eaip/fetch.py` fetches 12 ENR pages plus
the menu and 116 AD 2 pages into an AIRAC cache; parsers cover ENR 1.6, 2.1, 2.2, 3.1, 3.2, 4.1,
4.4 (fetched, not parsed), 5.1, 5.2, 5.3, 5.5, 5.6 and AD 2. `scripts/export_all.py` writes 37 JSON
files from one cache (2026-12-24 export): 23 data/meta files (19 direct renderer inputs,
`obstacles-meta.json`, `matz_raw.json`, `tmz_rmz.json`, `aiaa_ata.json`) plus 14 failure/skipped
sidecars. `caa-map` converts `matz_raw.json` to `matz.json` and carries `fir_uir.json` data-only,
giving 20 data files in `data/full`; `tmz_rmz.json` and `aiaa_ata.json` are not yet copied there
(caa-map C43). `tests/` runs offline: 651 tests (full suite 651/651 OK 2026-12-30; L17 chart
tests included). L1, L3, L4, L5,
L7, L10, L13 and L14 are done and committed; `.cache/eaip-lib/2026-12-24` exists (fetched 2026-12-25),
VFR 2026-10-29, VRP 2026-09-03, obstacles 2026-11-26 caches exist.

Commands:
- Tests: `uv run python -m unittest discover -s tests` (files named test_*.py).
- Export the default fixtures: `PYTHONPATH=. uv run python scripts/export_all.py`.
- Export a cached AIRAC date: `PYTHONPATH=. uv run python scripts/export_all.py --date 2026-11-26 --out-dir out-live`.
- Fetch (live, only when told): `PYTHONPATH=. uv run python scripts/fetch_eaip.py --date <date> --pages enr|ad2|all`.

## Known issues (verified or last observed 2026-12-30)

- **Woodvale VFR row fails**: the NAV row prints FREQ `121`, but ENR-5.5/2.2 print Woodvale Radio
  channel 121.005 and there is no cached AD 2 EGOW page. Left failing rather than guessed. The
  2026-12-24 export exits 1 on this row (1 VFR failure); no VFR failure sidecar is written. Open (L10).
- **ABERDEEN CTA 3 is restored on 2026-12-24**: the newer ENR-2.1 page parses, `enr_failures.json`
  is empty and `ctas.json` has 383 entries (was 382 on 2026-11-26). The 2026-11-26 incomplete arc
  (`radiuscentred onto`) is historical.
- **Danger AUP/UUP records are not exported**: `export_danger` exports UNL (E79) but sends 227
  `As Per AUP / UUP` Danger Area records to `danger_skipped.json`, together with 966 `uas_only`
  Restricted Area records (1,193 total on 2026-12-24; was 227 + 812 = 1,039 on 2026-11-26). The chart
  has no agreed boundary/label treatment for AUP records. Open decision.
- **ENR 5.2 exports AIAA/ATA only (L3)**: 14 records (9 AIAA + 5 ATA) exported to `aiaa_ata.json`,
  0 failures; 6 rows have blank frequency lists. The other 79 parsed rows are not exported pending a
  chart-visibility decision (MTA 12, TRA 11, TRAG 29, AARA 15, ARA 2, NSGA 8, ASAC 1, NFT 1) — L15.
- **ENR 3.1, 3.2 and 4.4 are fetched but not parsed** (E140). They are the route tables and the
  significant-point name-code list; only needed if caa-map asks for route/point labels.
- **ENR 5.3 exports only three categories**: HIRTA, GVS and laser (96 records on 2026-12-24: HIRTA 38,
  GVS 40, laser 18; was 95 before the 2026-12-24 Malvern laser site). The page's ranges, flares,
  exercise/technical areas and other categories are parsed but deliberately not exported. 29 of the
  38 HIRTAs are below the legend's 0.5 NM chart threshold — undecided (L8).
- **CTR frequency and squawk**: AD 2 CTRs get AD 2.22 FMC values (E17–E19), 26 CTRs have exported
  squawks on 2026-12-24. ENR-2.1 airspace still exports an empty `squawk` (the page carries no
  machine-readable code), and 268 of the 422 CTA/TMA entries have a blank chart frequency by the
  E8e rule (109 verified by hand; was written as 421).
- **Prestwick CTA 1–6 frequency is unverified**: the chart rule predicts 129.455 over the eAIP
  124.630 and `frequency_verified` is False (E8d/E8e).
- **L1/E3b is settled**: `__get_current_version` now returns `airac_effective_date(today)` with zero
  HTTP requests; the per-day probe is gone. `eaip_date` override still skips discovery.
- **E5c is open (L2)**: compass-worded arcs still raise `BoundaryError`; `eaip/airfield.py` still uses
  the legacy `eaip/airspace/lateral/` classes (`Line`, `Arc`, `Parallel`, `Circle`) rather than
  `boundary.py`, and `Line.end` still reads the next lateral line.
- **Exclusions held in remarks are unread**: verified on 2026-12-24 data — BELFAST TMA 1 ("But
  excluding the Belfast CTR") and BRIZE NORTON CTR ("excluding any Airspace which is within the ATZ
  of Oxford Aerodrome") have `exclusions == []`.
- **L975 Crossing Area** remains unverified: the fixture remarks say "bounded by straight lines
  joining ..."; E6/E8 did not resolve whether they describe a different shape.
- **AD 2.19 exports NDB and DME rows only** (59 NDB, 49 DME; L7 done). The other 282 rows with
  coordinates (ILS/LOC 84, ILS/GP 81, ILS/DME 45, VOR/DME 71, VOR 1, TACAN 0) are not exported; the
  49 DMEs stay in the export and are flagged `duplicate_of_enr41` when ENR-4.1 has the same ident and
  coordinates (only EGNE GAM and EGNT NEW).
- **AD 2.19 DME elevation is not exported**: all 49 DME rows print an elevation (`NNN FT`) but the
  record has no elevation field (L16).
- **DME/NDB remark text lines run together without spaces**: AD 2.19 remark cells with `<br/>` lines
  concatenate without a separator (same as the 59 NDBs); EGCC IMC is `-` (1 null remark) (L16).
- **Pickle cache** at `~/.cache/eaip-lib` can break across code changes and has no expiry
  (`eaip/__init__.py`). The fetched-HTML cache is separate and repo-local
  (`.cache/eaip-lib/<date>/`) (L16).
- **`Airfield.ppr` is still hardcoded `False`** (`eaip/airfield.py`) (L16).

## Tasks E1–E15 (historical, all settled except E3b and E5c)

### E1 [x] Offline airfield test — fixture-based, no network.
### E2 [x] Fix missing await in get_airfields_icao — test offline by patching the version lookup.
### E3 [x] Compute the AIRAC date instead of probing — arithmetic added; not wired in (see E3b).
### E3b [x] Wire AIRAC arithmetic into latest-release discovery — done by L1 (2026-12-25): `__get_current_version` returns `airac_effective_date(today)` with zero HTTP requests; `eaip_date` override kept.
### E4 [x] ENR-2.1 table to raw records — 419 fixture records, vertical limits as a `bands` list.
### E5a [x] Boundary geometry: vertices, arcs, latitude lines — 416/419 fixture records parse.
### E5b [x] Boundary geometry: exclusions and same-extent references.
### E5c [ ] AD 2.17 ATZ boundaries and compass-worded arcs (partial). `parse_ad2_boundary` and the
CTR/ATZ export are done; compass-worded arcs still raise, there is no Redhill compass-arc test, and
`eaip/airfield.py` still imports the legacy lateral classes. Remaining scope: resolve compass words
by matching the word to the arc's initial tangent, switch `airfield.py` to `boundary.py`, delete the
legacy classes, keep all current exports byte-identical.
### E6a [x] ENR-5.1 raw records — 1,307 fixture records (446 Danger, 859 Restricted, 2 Prohibited).
### E6b [x] ENR-5.1 geometry — 1,307/1,307 parsed; coastline chords flagged approximate.
### E7 [x] ENR-4.1 navaids — 54 raw records (20 VOR/DME, 1 VOR, 31 DME, 2 NDB).
### E8a [x] ENR-2.1 JSON export — 382 CTA, 1 CTR, 39 TMA (fixtures; live 34 CTRs after E14).
### E8b [x] JSON export: danger and navaids — later reduced by E8f.
### E8c [x] ENR-2.1 frequency selection and danger ident labels.
### E8d [x] Manual frequency check against the real CAA chart (James) — 109 records checked; Prestwick
still unchecked; results drove E8e.
### E8e [x] Chart-truth frequency rule and chart/eAIP export fields — first unit, ACC prints nothing,
secondary/emergency dropped, largest DOC wins; `frequency`, `frequency_eaip`, `frequency_on_chart`,
`frequency_verified` exported.
### E8f [x] Keep unmanned-aircraft-only areas out of danger.json — 812 `EGRnU` records skipped.
### E9 [x] MATZ and VRP sources — MATZ is eAIP ENR 2.2; VRPs are the NATS VRP CSV.
### E10 [x] Arc endpoints on the published vertices — interpolated radius; 115 boundaries changed.
### E11a [x] Sequential eAIP fetch into an AIRAC cache.
### E11b [x] Fetch command and menu discovery.
### E11c [x] Export from the fetched page cache.
### E11d [x] Require every ENR page in the chosen page directory.
### E12 [x] Remove deleted eAIP amendment content.
### E13 [x] Isolate ENR-2.1 boundary failures (`enr_failures.json`).
### E14 [x] Numbered and compass-suffixed CTRs from AD 2.17 (live ctrs 25 -> 34, atzs 106).
### E15 [x] Duplicate-name guard in `parse_boundaries` and plan update.

## Work done since this plan was last updated (2026-12-01 → 2026-12-27)

The plan above stopped at E15; the work actually carried the suite from 261 to 605 tests (569 at the
2026-12-20 snapshot). Each item
was committed on its own (see `git log` and `docs/PROGRESS.md` for evidence and cache-diff numbers).

| Area | Tasks | Outcome |
|---|---|---|
| AD 2 export | E42, E117, E128, E136 | Services, approach-chart titles, VDF and name source in `airfields.json`; runway `true_bearing_deg` and `threshold`; `light_beacon` (29: 19 ABN, 10 IBN); decimal THR elevation; beacon audit found no misses. |
| CTR/FMC | E17, E18, E19, E44 | AD 2.22 FMC frequency and squawk per CTR; override table moved out to caa-map; `fmcs.json` (30 records). |
| LARS | E43, E43b, E43c | ENR 1.6 fetched, parsed and exported to `lars.json` (27 units) with stale-file handling. |
| VFR / VRP / obstacles | E25, E26, E29, E30, E40 | VFR database CSV to `vfr_sites.json` (671; 483 active, 188 disused); VRP CSV to `vrps.json` (404); NAV frequency typing (`frequency_type`, MHz/kHz); VFR obstacle XLS to `obstacles.json` (10,789) plus meta. |
| MATZ / military ATZ | E60, E60b, E60c, E68a, E95 | `matz_raw.json` (27 rows, Warton null core); `military_atzs.json` (36; 34 circles, 2 null-centre multi-arc) with unit, callsign and frequency from E95. |
| ENR 5.1 danger | E79, E83 | `UNL` upper limits exported (42); `markers` (`suacs`, `suaais`, `preflight`, `si`) exported (239 records with markers). |
| ENR 5.2/5.3/5.5/5.6 | E76, E86, E97, E105, E133 | All four pages fetched. ENR 5.5 -> `aerial_sites.json` (380; 12 activity types); ENR 5.6 -> `bird_areas.json` (19); ENR 5.3 -> `enr53_hazards.json` (HIRTA 38, GVS 40, laser 17 after E133); same-extent geometry resolved for MOD PORTON DOWN. |
| Navaids | E118, E119, L5, L7 | ENR-4.1 `navaids.json` (31 DME + 2 NDB); AD 2.19 `aerodrome_navaids.json` (108 records: 59 NDB on 53 aerodromes + 49 DME, GAM/NEW flagged `duplicate_of_enr41`); `fir_uir.json` (4 records). |
| Fetch coverage | E76, E140 | ENR 5.2/5.3/5.5/5.6 and ENR 3.1/3.2/4.4 added to `ENR_PAGES` (12 ENR pages). |
| L-series follow-up (2026-12-20 → 2026-12-27) | L1, L3, L4, L13, L14 | L1 zero-request AIRAC discovery; L3 `enr52.py` + `aiaa_ata.json` (14 records, 0 failures; 79 other rows unexported); L4 TMZ/RMZ flags on 22 CTA + 10 TMA and `tmz_rmz.json` (7 records, 1 failure LAND'S END RMZ); L13 ENR-4.1 split type across lines; L14 multiline AD 2.17 limits + dated `airfields.json` source. Latest cache export `--date 2026-12-24` writes 37 JSON files and exits 1 only on Woodvale VFR row 546 (plus LAND'S END RMZ sidecar). |
| Tests | all | 261 -> 605 tests (full suite 605/605 OK on 2026-12-27); default `out/` remains byte-identical unless the export changed by design. |

## Work to be done

**Open task order (value and dependency):** L16 (small export/airfield defect clean-up), L11 (cross-repo
hand-off recipe + export docstring), L15 (ENR 5.2
other 79 rows visibility — decision), L9 (hospital/VFR HELI dedup key — unblocks caa-map C34), L8
(ENR 5.3 categories/HIRTA threshold — decision), L6 (FMC geometry/squawk — unblocks caa-map C30), L2
(compass arcs/legacy lateral classes), L12 (publication/licence, with caa-map C40). Tasks E1–E15 are
settled except E5c (now L2).

### L1 [x] Wire the AIRAC date (was E3b)
Files: `eaip/__init__.py`, `tests/test_airac.py`.
Use `airac_effective_date`/`next_airac_date`, keep the `eaip_date` override, at most one confirming
request when run live, delete the per-day probe. Check: offline tests around cycle boundaries; a
live run (only when told) makes at most one discovery request.

### L2 [ ] Compass-worded arcs and legacy lateral classes (was E5c)
Files: `eaip/airspace/boundary.py`, `tests/test_boundary.py` first; then `eaip/airfield.py`,
`eaip/airspace/airspace.py`, `tests/test_airfield.py` in a follow-up session.
Resolve "thence south/north by the arc" from the arc's initial tangent, add a Redhill compass-arc
test, switch `airfield.py` to `parse_ad2_boundary`, delete the now-unused lateral classes. Check:
`out/` byte-identical, suite green, no `BoundaryError` on the fixture.

### L3 [x] ENR 5.2 military exercise areas and AIAA/ATA
Files: new `eaip/enr52.py`, `eaip/export.py`, tests first; then `scripts/export_all.py`, tests.
Parse the table with the ENR-5.1 machinery. Export AIAA/ATA first (9 + 5 records, legend overlays)
with name, limits, frequency and boundary; decide chart visibility for the remaining 79 rows (MTA,
TRA, TRAG, AARA/ARA, NSGA, plus one ASAC and one NFT approach area) before exporting them. Check:
fixture counts and six named records; no other output changes.

### L4 [x] TMZ and RMZ flags — done (2026-12-20)
Files: `eaip/enr21.py`, `eaip/export.py`, tests.
ENR-2.1 remarks name TMZ on 27 CTA/TMA records; AD 2.17 has 3 TMZ and 5 RMZ rows currently skipped by
`_ad2_target`. Export a `tmz`/`rmz` flag (and geometry where the row is a shape), keeping existing
fields untouched. Check: counts against the cached page, `ctas`/`tma`/`atzs` diff limited to the new
flags.
Done: strict ENR-2.1 remark matcher flags 27 records (22 CTA / 5 TMA, 32 exported entries);
`tmz_rmz.json` has 7 unique AD 2.17 records (3 TMZ, 4 RMZ; 6 shapes, 1 prose-only LAND'S END RMZ
reported in `tmz_rmz_failures.json`). Existing files unchanged except `ctas.json`/`tma.json` new flags
and `obstacles-meta.json` `generated_at`; detail in `~/caa-map/trial-new/l4.txt`.

### L5 [x] FIR/UIR boundaries — done 9f47b95 (2026-12-18)
Files: `eaip/export.py`, tests.
LONDON and SCOTTISH FIR/UIR boundaries already parse and are then skipped. Export them to
`fir_uir.json` with name, class, limits and boundary. Check: 2-4 records, closed boundaries,
well-formed; caa-map draws them in a later task.
Done: `fir_uir.json` exports 4 records; committed 9f47b95 (2026-12-18, pushed). `caa-map` carries it
data-only until C28.

### L6 [ ] FMC boundary geometry and chart squawk
Files: `eaip/export.py`, `eaip/enr21.py`, tests.
`fmcs.json` has code, frequency and boundary prose but no geometry and the airspace `squawk` is
empty. Parse the prose where it is a shape; keep unknown prose in the record rather than guessing.
Check: fixture records with a parsed boundary and an explicit failure list for the rest.

### L7 [x] AD 2.19 remaining navaid rows (decision + export) — done 9f47b95 (2026-12-18)
Files: `eaip/export.py`, tests.
Decide whether ILS/LOC, ILS/GP, ILS/DME, DME, VOR/DME and VOR rows (390 with coordinates) should be
exported and how they de-duplicate against ENR-4.1. If yes, add a typed `aerodrome_navaids` record
set without changing the 59 NDB records. Check: counts by type, no duplicate id+coordinates in the
combination caa-map is meant to draw.
Done: the 49 DME rows are exported after the unchanged 59 NDBs (`aerodrome_navaids.json` 108
records); the other row types stay unexported. Only EGNE GAM and EGNT NEW duplicate ENR-4.1
(ident+coordinates) and are flagged `duplicate_of_enr41` (retained). Committed 9f47b95
(2026-12-18, pushed).

### L8 [ ] ENR 5.3 remaining categories and the HIRTA threshold
Files: `eaip/export.py`, `tests/test_enr53.py`.
Decide whether small-arms ranges, flares, exercise/technical areas and the 29 HIRTA circles below
0.5 NM are chart-visible; export only what the decision names. Check: counts and a documented list
of deliberately unexported categories.

### L9 [ ] Hospital helipad / VFR heliport overlap
Files: `eaip/export.py`, tests.
ENR 5.5 exports 60 `hospital` aerial sites; `vfr_sites.json` already has 98 HELI sites. Add an
explicit link or de-duplication key (name + coordinates) so the renderer does not draw two symbols
at one site. Check: match report on the cached page, no records dropped from either file.

### L10 [x] Resolve the two failing records or document them permanently
Files: `eaip/vfr.py`/`eaip/export.py`/`eaip/airspace/boundary.py` only if a real fix is found;
otherwise docs/tests.
Woodvale VFR row 546 `frequency '121'` and LAND'S END RMZ (EGHC) arc centre `(STM NDB)` in AD 2.17
are the current export failures. (ABERDEEN CTA 3 parses on 2026-12-24.) Do not guess a radius,
centre or frequency. Either fix from a newer page or add a permanent `docs/PROGRESS.md` note and a
test pinning each failure reason; `tmz_rmz_failures.json` stays 1 and the VFR failure is reported on
stderr/log. Check: export exit 1 is either gone or explained by name.
Done (L10/L10b): Woodvale documented and pinned with its exact failure reason; LAND'S END RMZ now
parses by accepting a bracketed navaid name straight after an arc or circle centre's coordinates
(centre from printed digits only, other unknown text still fails); `tmz_rmz_failures.json` is now 0
and the EGHC record has a closed 67-point boundary.

### L11 [ ] Cross-repo data hand-off
Files: `scripts/export_all.py` docstring, `docs/OVERVIEW.md`, `docs/PROGRESS.md` only if asked.
Keep a documented recipe for a full refresh: fetch (`--date`), export (`--out-dir`), assemble
(`caa-map/tools/assemble_data.py`), then caa-map's `check_full.sh`. State in the export docstring
which of the current 37 JSON files are renderer inputs/data files and which are sidecars (update
the stale 33/21/12 counts; include `tmz_rmz.json` and `aiaa_ata.json` and their failures). Use a
persistent export source directory rather than `/tmp` if agreed. Check: a fresh cache + export
reproduces the committed caa-map `data/full` counts, except for documented differences.

### L12 [ ] Publication/licence decision (with caa-map)
Confirm that storing derived JSON and a rendered chart is acceptable under the NATS terms and the
CAA artwork licence before any full output is published. No code change.

### L13 [x] ENR 4.1 type split across lines — done 2026-12-26
Files: `eaip/enr41.py`, `tests/test_enr41.py`, `PLAN.md`, `docs/PROGRESS.md`.
Join a printed type continued on a following line starting with `/` (2026-12-24 ADN prints
`VOR` then `/DME`); keep the row-id mismatch and unknown-type checks strict.
Done: `_parse_type` joins `/` continuation lines; tests first for split/unsplit VOR/DME,
plain VOR and mismatch; full suite 603/603 OK. Cache export `--date 2026-12-24` runs to the
end (exit 1 only Woodvale VFR; `tmz_rmz_failures.json` still has LAND'S END RMZ); detail in
`~/caa-map/trial-new/l13.txt`.

### L14 [x] AD 2.17 multiline limits and airfields source date — done 2026-12-27
Files: `eaip/export.py`, `scripts/export_all.py`, `tests/test_export_ad2.py`,
`tests/test_export_airfields.py`, `PLAN.md`, `docs/PROGRESS.md`.
The 2026-12-24 EGGW AD 2.17 cell prints `Upper limit:` / `3500` / `FT` / `ALT` on
separate lines; parse it without losing the unit, and use the exported page date
for `airfields.json` `source`. Check: `LONDON LUTON CTR` export is
`3500 FT ALT`, all `airfields.json` sources say `2026-12-24`, no other bare-number
limits, full suite green.
Done: `_ad2_limits` collapses whitespace and stops captures at the next label;
`export_all` passes the `--date` (or manifest date) to the airfields source;
tests first, targeted 94/94, full suite 605/605 OK. Cache export `--date 2026-12-24`
differs from L13 only in `ctrs.json` LONDON LUTON CTR upper_limit,
`airfields.json` source across 116 records, and `obstacles-meta.json` timestamp;
detail in `~/caa-map/trial-new/l14.txt`.

### L15 [ ] ENR 5.2 remaining 79 rows: visibility decision and export
Files: `eaip/enr52.py`, `eaip/export.py`, `scripts/export_all.py`, tests.
Decide with James which of the 79 parsed non-AIAA/ATA rows (MTA 12, TRA 11, TRAG 29, AARA 15, ARA 2,
NSGA 8, ASAC 1, NFT 1) are chart-visible; export only the decided categories to a documented
file/sidecar without changing `aiaa_ata.json`. Check: fixture counts, explicit unexported list, no
other output changes.

### L16 [ ] Export/airfield defect clean-up
Files: `eaip/export.py`, `eaip/airfield.py`, `eaip/__init__.py`, tests.
Fix the small known defects: export AD 2.19 DME elevation (all 49 rows print `NNN FT`), join NDB/DME
remark `<br/>` lines with spaces, parse `Airfield.ppr` instead of hardcoding `False` (or document
why not), and give the `~/.cache/eaip-lib` pickle cache an expiry/version guard. Check: targeted
tests and byte-diff against the 2026-12-24 export limited to the named fields; full suite green.

## Working method

- Session prompt: "Read AGENTS.md and PLAN.md. Do task <ID> only. Stop and report when done."
- Each task lists its files and acceptance check. If it needs more than that, stop and report.
- Human: review `git diff`, run the acceptance check, commit. Paste anything odd to Claude before retrying.
- Fail twice = stop and ask. Don't weaken tests to make something pass.
- End each session by appending 3-5 lines to `docs/PROGRESS.md`.

### L17 [x] ENR 6-18 altimeter setting regions — done 2026-12-29, corrected L17b 2026-12-30
Files: `eaip/enr618.py`, `eaip/fetch.py`, `scripts/fetch_eaip.py`, `scripts/export_all.py`,
`requirements.txt`, `tests/test_enr618.py`, `tests/test_fetch_cli.py`, `PLAN.md`, `docs/OVERVIEW.md`,
`docs/PROGRESS.md`.
Fetch the ENR 6-18 PDF through the dynamic ENR 6 chart-index link, extract vector dotted/FIR
paths and printed coordinate pairs, fit a conic projection automatically, close ASR gaps
along dotted/FIR linework, and export `asr.json` with the 20 ENR 1.7 regions (ASR codes 01-21,
no code 06), shared boundary segments with side regions/source, connector and FIR-edge metadata,
label points, chart date, fit diagnostics/classified outliers and coordinate-pairing audit.
Done: ENR-6 / ENR-6-18 fetch and cache support; PDF extractor with 22 dotted and 69 FIR paths;
robust Lambert fit (cone 0.85294, median 0.321 NM, worst 7.109 NM); 20 closed valid ASR polygons
and no gaps (no `SCOTTISH` ASR: the small `Scottish TMA` word is ignored and missing bold names fail
loudly); BELFAST closed along FIR C675 outer edge (2.211 NM) plus 0.377 NM snap instead of the old
straight connector; 223 shared segments (212 `dotted`, 11 `connector`, 0 `fir`) plus top-level 18
connectors (each source `connector`, length NM, adjacent regions, >3 NM flag) and 1 FIR edge;
only PORTLAND-CHATHAM connector #5 exceeds 3 NM (3.292 NM, flagged); all six >3 NM outliers are
FIR/CTA annotations and no coordinate label has multiple longitude candidates. Tests first in
`tests/test_enr618.py` (28 tests; chart fetch cases in `tests/test_fetch_cli.py`); full suite
633 tests OK in 345.610 s; details in `~/caa-map/trial-new/l17b.txt` and `docs/PROGRESS.md`.

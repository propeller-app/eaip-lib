# eaip-lib plan
Goal: extract everything caa-map needs from the NATS eAIP and export it as JSON in caa-map's schema
(see ../PLAN.md data contract). Tasks are small and independent. One per session.
Fixtures are saved eAIP pages in tests/fixtures/. The human saves them; never fetch from the network.

## Known issues
- Line.end bug in legacy eaip/airspace/lateral/; superseded by boundary.py; E5c should switch airfield.py to boundary.py and delete the legacy classes
- Latest-release discovery fires ~30 concurrent requests
- Pickle cache at ~/.cache/eaip-lib can break across code changes; no expiry
- ppr is hardcoded False
- Exclusions that live in remarks, not boundary_text: BELFAST TMA 1 ('But excluding the Belfast CTR'), BRIZE NORTON CTR ('excluding any Airspace which is within the ATZ of Oxford Aerodrome'). exclusions is therefore incomplete until E8 decides whether to carry remarks across as a free-text note or turn them into exclusions entries.
- L975 Crossing Area remarks (fixture lines 14843, 14878, 14920) say 'bounded by straight lines joining ...'; check in E6 or E8 whether these records describe a different shape.
- caa-map follow-up (separate repo): AGL/FL/UNL/AUP in danger_area_map_data, rotation sign visual check at STN, blank squawk, and 259/413 airspace entries whose `frequency` is now '' (chart prints nothing for ACC-first records; `frequency_eaip` keeps the eAIP pick)

## Tasks

### E1 [x] Offline airfield test
Human prerequisite: tests/fixtures/EG-AD-2.EGKR.html saved from the live eAIP (large: read with grep -n / head -c only).
Files: tests/ only. Rewrite tests/airfield.py to use eaip.get_airfield_from_raw_html on the fixture with a fixed
datetime; rename to tests/test_airfield.py. Assert icao EGKR, the name, lat/long within 0.01, at least one runway
and one radio. Report the expected values and where in the fixture you read them.
Check: `uv run python -m unittest discover -s tests` runs the test, passes, no network.

### E2 [x] Fix missing await in get_airfields_icao
Files: eaip/__init__.py, one new test file. Add the await. Test offline by patching the version lookup.
Do not: change anything else in that function.
Check: unit tests pass offline.
Read: OVERVIEW

### E3 [x] Compute the AIRAC date instead of probing — probe left in place; arithmetic added but not wired in
Human prerequisite: note one known AIRAC effective date from the eAIP index page and give it to the task.
Files: eaip/__init__.py, tests. Replace the ~30-request probe with date arithmetic (28-day cycles from the given epoch).
Keep an explicit eaip_date override. At most one confirming request, only when run live.
Check: offline tests of the date function for several dates around cycle boundaries.
Read: OVERVIEW

### E3b [ ] Wire AIRAC arithmetic into latest-release discovery: use airac_effective_date/next_airac_date, keep the eaip_date override, at most one confirming request when run live, remove the ~30-request probe

### E4 [x] ENR-2.1 table to raw records — 419 records (incl. BRIZE, row_id None); vertical limits as `bands` list
Human prerequisite: tests/fixtures/EG-ENR-2.1.html saved (the CTA/CTR/TMA page).
Files: new eaip/enr21.py, new tests. Parse the table into records: name, class, upper/lower limit text,
raw boundary text, frequency/callsign, remarks. No geometry yet.
Check: test asserts the record count and three named records against the fixture.
Read: OVERVIEW

### E5a [x] Boundary geometry: vertices, arcs, latitude lines
Files: new eaip/airspace/boundary.py, new tests/test_boundary.py. Parse E4 boundary_text into a closed list of
{lat,lng} with stdlib math only: vertices, clockwise/anti-clockwise arcs (stated radius, 3 degree step),
lines of latitude (0.5 degree step), optional labels after vertices, "to -". Raise BoundaryError on anything else.
Check: 416/419 parse; only LONDON UIR, SCOTTISH UIR and LONDON GATWICK CTA fail; arcs cross north both ways.

### E5b [x] Boundary geometry: exclusions and same-extent references
Files: eaip/airspace/boundary.py, tests. Handle the "but excluding" sentence (LONDON GATWICK CTA) and resolve
"Same extent as" (LONDON UIR, SCOTTISH UIR). Daventry record if still failing.

### E5c [ ] ATZ boundaries from AD 2.17
Files: eaip/airspace/boundary.py, eaip/airfield.py, tests. Parse AD 2.17 ATZ text with the same parser.
Compass-worded arcs ("thence south/north by the arc") must be resolved by matching the word to the arc's
initial tangent (direction of travel at the arc start), NOT by mapping south/north to clockwise; Redhill ATZ
in tests/fixtures/EG-AD-2.EGKR.html is the test case.
Check: Redhill ATZ parses, closes, stays within 0.1 NM of 2 NM, and its clockwise sweep is monotonic.

### E6a [x] ENR-5.1 danger, prohibited, restricted areas: raw records
Files: new eaip/enr51.py, new tests/test_enr51.py.
Human prerequisite: tests/fixtures/EG-ENR-5.1.html. Parse the single ENR-5.1 table into 1307 raw records:
ident/name from the TAIRSPACE;CODE_ID + TAIRSPACE;TXT_NAME pair, section from the dividers
(Danger 446, Prohibited 2, Restricted 859), boundary_text as printed (unparsed), limits from the
hidden TAIRSPACE_VOLUME tags (VAL/UOM/CODE upper/lower plus ANNOTATION, absent parts None),
remarks and activation. Dividers and header rows are not records. No geometry, no network.
Check: 1307 records, unique idents, section counts, six named records (incl. EGR157's 5 arcs),
EGR1U001A's 2000 FT AGL, 211 circles, 7 M/FT circles, 147 latitude records, and the raw
EGD012 coastline phrase and EGR160 Thames exclusion.

### E6b [x] ENR-5.1 geometry — 1307/1307 parsed (1096 polygons, 211 circles, 7 coastline chords flagged approximate, EGR160 exclusion); ENR-2.1 419/419 unchanged
Files: eaip/enr51.py, eaip/airspace/boundary.py, tests.
Parse each boundary_text into a closed boundary with E5a/E5b code; add circle support and check areas.
Do not subtract exclusions or follow natural features. Decisions:
1. Lines of latitude: reuse boundary.py's existing parallel handling.
2. Non-NM circles (7): convert the radius to NM internally (1 m = 1/1852 NM, 1 ft = 0.3048 m);
   keep the printed radius and unit in the result.
3. Thames sentence (EGR160): treat any trailing sentence starting "Excluding ..." as an exclusions
   note with no geometry subtracted, the same rule as "but excluding" in E5b.
4. Coastline/river phrases (6 records, 7 phrases: EGD012, EGD031, EGD138D, EGD401, EGD710 x2,
   EGD802): draw straight chords between the printed endpoints, flag each affected record as
   approximate, and keep the printed feature phrase in an "approximations" list. Never silent;
   E8 decides whether to export flagged records.
5. Circle wording: circles say "centred at", arcs say "centred on"; accept each only where it appears.

### E7 [x] ENR-4.1 navaids
Human prerequisite: tests/fixtures/EG-ENR-4.1.html. Output: id, name, type, frequency, dme, location, variation if listed.
Done: `eaip.enr41.parse_enr41` returns 54 raw records (20 VOR/DME, 1 VOR, 31 DME, 2 NDB); suite 91/91.

### E8a [x] ENR-2.1 JSON export (ctas.json, ctrs.json, tma.json)
Files: new eaip/export.py, new tests/test_export_airspace.py. Writes one entry per band, routes by name keyword, skips FIR/UIR/OCA.
Done: `eaip.export.write_airspace_files` writes 382 CTA, 1 CTR and 39 TMA entries (422 total) plus 6 skipped records; suite 103/103.

### E8b [x] JSON export: danger and navaids
Files: extend eaip/export.py, tests. danger.json: export 1035 records whose upper limit has digits (ALT 315, AGL 661, FL 59), limits as printed with 'FL 195' -> 'FL195'; the 272 UNL/AUP records go to danger_skipped.json with reason; extra keys section, approximate (bool), source; follow-up task in caa-map to make the renderer handle AGL/FL/UNL/AUP. vors.json: only the 21 rows with a VOR component (20 VOR/DME + PTH); id, location, frequency as str(value) e.g. '114.3', dme = 'DME' in components, rotation = -(declination if present else magnetic_variation) with the sign in one constant; sanity-check CPT and BIG against the old file.
Done: `eaip.export.write_danger_vors_files` writes 1035 danger entries + 272 skipped (227 AUP, 45 UNL) and 21 VORs + 33 skipped (31 DME, 2 NDB); suite 118/118.

### E8c [x] ENR-2.1 frequency selection and danger ident labels
Files: eaip/enr21.py, eaip/export.py, tests, scripts/frequency_check.py.
Done: done; frequency rule skips instructed/emergency annotations; frequency_annotation + frequency_ambiguous added; danger ident stripped + eaip_ident; rotation -0.0 fixed; E8d manual check added

### E8d [x] Manual frequency check against the real CAA chart (James)
Done: 40 of the 80 label lines checked (expanding to 109 CTA/TMA records); chart edition was not reported, and the eAIP carries AIRAC amendments up to 29 OCT 2026. Results drove E8e. Prestwick remains unchecked.
Compare the frequency printed on the chart with the exported value, and note the chart edition date: the eAIP data here carries AIRAC amendments up to 29 OCT 2026, so a chart older than that may differ for reasons that are not rule errors. Full list of ambiguous entries: run `PYTHONPATH=. uv run python scripts/frequency_check.py` and read out/frequency_check.txt.

 Record | Exported now | Other candidate | What the check decides
 LONDON GATWICK CTA | 126.825 | 118.950 / 129.025 (instructed by ATC), 121.500 (emergency) | Confirms the narrow rule on its own origin case
 PRESTWICK CTA 1-6 | 124.630 | 129.455 | Narrow vs wide rule ("As directed" secondary)
 DAVENTRY CTA 1, 2, 10 | 119.530 | 134.430 | Narrow vs wide rule
 BRIZE NORTON CTR | 119.005 (ZONE) | 124.280 (RADAR) | Which unit the chart prints
 BERRY HEAD CTA 1 | 134.755 (LONDON CONTROL) | 125.855 (CARDIFF RADAR) | Whether the first unit is right for en-route CTAs
 LONDON TMA 1 | 118.825 | 13 further London Control values | Only if the chart prints a frequency; TMA labels in caa-map do not read frequency, so low priority
 MANCHESTER TMA 1 | 128.055 (SCOTTISH ACC) | 118.580 (MANCHESTER APP) | Same: low priority

 Decision rules for the follow-up session (apply after James reports results; if anything does not fit a rule, stop and ask Claude, do not guess):
 R1 Gatwick. Chart shows 126.825: narrow rule confirmed, no change. Anything else: stop and report; the rule fails on the case it was built from.
 R2 Prestwick and Daventry together. If the chart shows the current picks (124.630, 119.530): keep the narrow rule and mark the "As directed" follow-up closed. If the chart shows the other candidates (129.455, 134.430): add "as directed" and "directed by atc" to the secondary-marker constant in select_frequency, update tests d/e (exported records that then differ from first-unit-first-frequency: Gatwick 1, Prestwick CTA 1-6 6, Daventry 3 = 10; SCOTTISH FIR and LONDON UIR are not exported), re-run the suite and the offline runner. If Prestwick and Daventry disagree with each other, or the chart shows a third value: do not change the rule; record each result in PLAN.md and ask Claude.
 R3 Brize Norton. 119.005: no change. 124.280: ask Claude (unit choice question). Both printed: note it for the caa-map follow-up (label format); no export change.
 R4 Berry Head. Chart shows 134.755: first-unit rule holds. Chart shows 125.855: ask Claude (a local-unit preference becomes necessary; do not implement it without a design decision).
 R5 TMA records. Record the result only; no code change.
 R6 Any other mismatch found while checking: add a line "NAME: exported X, chart Y" under a "Frequency mismatches" heading in PLAN.md. If 3 or more mismatches share a pattern (same unit type, same annotation wording), stop and ask Claude. A per-record override table is one possible fix but needs a design decision first; do not build it.
 R7 When every R-rule is resolved, tick E8d and add the date and the chart edition used.

### E8e [x] Chart-truth frequency rule and chart/eAIP export fields
Files: eaip/export.py, tests/test_frequency_annotations.py, tests/test_export_airspace.py, scripts/frequency_check.py.
Done: read-only survey (`/tmp/opencode/e8e_survey.txt`) found exactly one rule reproducing all 109 checked records: take the first unit; if its name ends `ACC` the chart prints nothing; otherwise drop secondary frequencies ("instructed by ATC", "emergency") and bare `(Note N)` references, then pick the largest `DOC ... NM` (ties keep document order). `chart_frequency` added; CTA/CTR/TMA entries export `frequency` (chart value, `''` when the chart is blank), `frequency_eaip` (the E8c pick), `frequency_on_chart`, and `frequency_verified` (only records in `CHART_VERIFIED_RECORDS`). 259/413 records are blank on the chart; 25 chart picks differ from E8c (Cardiff 8, Manchester 6, Channel Islands 5, Prestwick 6); suite 147/147 offline.
Run: `PYTHONPATH=. uv run python scripts/export_all.py` regenerates every `out/` JSON from the saved fixtures, offline (`scripts/export_all.py`, smoke-tested by `tests/test_export_all.py`).
Follow-ups:
- Prestwick CTA 1-6: the rule predicts 129.455 (DOC 40 NM) over 124.630; not in the checked evidence, so `frequency_verified` is False. Needs a chart look (E8d R2).
- caa-map: 259 entries now have an empty `frequency`; check the renderer omits the label cleanly.
- Portsmouth 120.230 in the E8d evidence belongs to Solent CTA, not Portsmouth CTA; include it in the next chart check.
- London/City has four eAIP values but one chart value (125.625); decide whether the caa-map label needs a dual-frequency note.

### E8f [x] Keep unmanned-aircraft-only areas out of danger.json
Files: eaip/export.py, tests/test_export_danger_vors.py, tests/test_frequency_annotations.py.
Done: the ENR-5.1 note (fixture line 16178) says idents starting `EGRnU` (n = one digit) apply to Unmanned Aircraft Systems only, "unless otherwise stated either in the remarks section or associated SI". 812 fixture records match `^EGR\dU` (659 `EGR<n>U<nnn><letter>`, 153 `EGR<n>U<nnn>`; 661 `2000 FT AGL`, 149 `FT ALT`, 2 `UNL`); no matching record says manned and no non-matching record says unmanned-only. `export_danger` skips them with reason `uas_only` before the UNL/AUP rule: danger 1035 -> 225, skipped 272 -> 1082 (`uas_only` 812, `As Per AUP / UUP` 227, `UNL` 43); the remaining danger limits are 166 `FT ALT` + 59 `FL`; suite 151/151, offline 151/151.

### E9 [ ] Investigate MATZ and VRP sources
Research only, no code: report where MATZ and VRPs are published and whether NATS eAIP has them.

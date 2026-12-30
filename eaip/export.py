import datetime
import json
import math
import os
import re
import typing

from bs4 import BeautifulSoup

from eaip.amendments import remove_noncurrent_amendments
from eaip.airspace.boundary import (BoundaryError, _ARC_RE, _COORD_RE,
                                    parse_ad2_boundary, parse_boundaries,
                                    parse_boundary)
from eaip.enr21 import _text_with_breaks, parse_enr21, tmz_rmz_flags
from eaip.enr22 import match_icao, parse_enr22, parse_military_atzs
from eaip.enr41 import parse_enr41
from eaip.enr51 import parse_enr51, parse_enr51_boundaries
from eaip.enr52 import (CHARTED_CATEGORIES as ENR52_CHARTED_CATEGORIES,
                        parse_enr52, parse_enr52_geometry)
from eaip.enr53 import (CHARTED_CATEGORIES, parse_enr53,
                        parse_enr53_geometry)
from eaip.enr55 import parse_enr55, parse_enr55_geometry, parse_enr55_types
from eaip.enr56 import parse_enr56, parse_enr56_geometry


_SOURCE = 'ENR-2.1'
_KEYWORDS = ('TMA', 'CTR', 'CTA')
_TARGETS = {'TMA': 'tma', 'CTR': 'ctrs', 'CTA': 'ctas',
            'FIR_UIR': 'fir_uir'}
_FILES = (('ctas', 'ctas.json'), ('ctrs', 'ctrs.json'),
          ('tma', 'tma.json'), ('fir_uir', 'fir_uir.json'),
          ('skipped', 'skipped_airspaces.json'))
FIR_UIR_FILE = 'fir_uir.json'
TMZ_RMZ_FILE = 'tmz_rmz.json'
TMZ_RMZ_FAILURES_FILE = 'tmz_rmz_failures.json'
LARS_FILE = 'lars.json'
LARS_FAILURES_FILE = 'lars_failures.json'
MATZ_FILE = 'matz_raw.json'
MATZ_FAILURES_FILE = 'matz_failures.json'
MILITARY_ATZ_FILE = 'military_atzs.json'
MILITARY_ATZ_FAILURES_FILE = 'military_atzs_failures.json'
AERIAL_SITES_FILE = 'aerial_sites.json'
AERIAL_SITES_FAILURES_FILE = 'aerial_sites_failures.json'
BIRD_AREAS_FILE = 'bird_areas.json'
BIRD_AREAS_FAILURES_FILE = 'bird_areas_failures.json'
ENR53_HAZARDS_FILE = 'enr53_hazards.json'
ENR53_HAZARDS_FAILURES_FILE = 'enr53_hazards_failures.json'
AIAA_ATA_FILE = 'aiaa_ata.json'
AIAA_ATA_FAILURES_FILE = 'aiaa_ata_failures.json'
NAVAIDS_FILE = 'navaids.json'
NAVAIDS_SKIPPED_FILE = 'navaids_skipped.json'
AERODROME_NAVAIDS_FILE = 'aerodrome_navaids.json'
AERODROME_NAVAIDS_SKIPPED_FILE = 'aerodrome_navaids_skipped.json'
_NAVAID_TYPES = ('NDB', 'DME')
_AD2_NAVAID_SOURCE = 'AD-2.19'
_NDB_FREQUENCY_RE = re.compile(
    r'^(\d+(?:\.\d+)?)\s*(kHz|MHz)$', re.IGNORECASE)
_DME_CHANNEL_RE = re.compile(
    r'^(?P<channel>\S+)(?:\s+(?P<value>\d+(?:\.\d+)?)\s*'
    r'(?P<unit>kHz|MHz))?$', re.IGNORECASE)
_LARS_NUMBER = '4.1.6'
_LARS_HEADERS = ('Unit', 'Position', 'Frequency', 'Service Radius',
                 'Availability')
_FL_RE = re.compile(r'^FL\s+(\d+)$')
_FREQUENCY_RE = re.compile(r'^(\d+(?:\.\d+)?)\s*(?:MHz)?$')
_SERVICE_FREQUENCY_RE = re.compile(r'\d{3}\.\d{3}')
# The eAIP prints the coordinates directly after the letters ("VDF505009.73N"),
# so there is no word boundary after VDF.
_VDF_RE = re.compile(r'\bVDF', re.IGNORECASE)
# DMS as printed in AD 2.2, AD 2.12 and AD 2.15: whole seconds ("511301N") or
# decimal seconds ("521436.97N"). Latitude is two degree digits, longitude
# three; the pair is separated by whitespace.
_POINT_RE = re.compile(
    r'(\d{2})(\d{2})(\d{2}(?:\.\d+)?)([NS])\s+'
    r'(\d{3})(\d{2})(\d{2}(?:\.\d+)?)([EW])')
# AD 2.15 prints an hours line either as the code alone ("HN") or starting a
# sentence ("HN during aerodrome operating hours.").
_BEACON_HOURS_RE = re.compile(r'^(HN|H24|HJ)\b', re.IGNORECASE)
# AD 2.24 chart file identifiers look like "AD 2.EGKK-8-1" or, on EGPG,
# "AD 2-EGPG-8-1". The middle number is the AD 2.24 subsection.
_CHART_ID_RE = re.compile(
    r'AD\s*2[.\-]\s*[A-Z]{4}-(\d+)-\d+', re.IGNORECASE)
_INSTRUMENT_APPROACH_CHART_PREFIX = 'INSTRUMENT APPROACH CHART'
_DOC_RE = re.compile(r'\bDOC\s+(\d+(?:\.\d+)?)\s*NM', re.IGNORECASE)
_BARE_NOTE_RE = re.compile(r'^\(?\s*Note\s+\d+\s*\)?\.?$', re.IGNORECASE)
_CLASS_RE = re.compile(r'^[A-G]$')
_SKIPPED_REASON = 'FIR/UIR/OCA or no CTA/CTR/TMA keyword'
_AD2_SECTION = 'AD 2.17'
# AD-2 fixtures are parsed offline; this date only affects the (unused here)
# chart links that get_airfield_from_raw_html builds.
_AD2_EAIP_DATE = datetime.datetime(2026, 1, 22)
_UPPER_LIMIT_RE = re.compile(
    r'Upper limit:\s*(.*?)(?=\s*(?:Lower limit:|Minimum limit:|Class:|$))',
    re.IGNORECASE)
_LOWER_LIMIT_RE = re.compile(
    r'Lower limit:\s*(.*?)(?=\s*(?:Minimum limit:|Class:|$))',
    re.IGNORECASE)
_CLASS_SPLIT_RE = re.compile(r'[^A-Za-z]+')
_AD2_FILENAME_RE = re.compile(r'^EG-AD-2\.([A-Za-z0-9]+)\.html$')
_AIRFIELDS_SOURCE = 'UK eAIP AIRAC 2026-11-26'
# The FMC paragraph is found by heading text, never by its section number:
# the number changes between aerodromes (AD 2.22.4 to AD 2.22.15).
_FMC_HEADING_RE = re.compile(r'frequency\s+monitoring\s+code',
                             re.IGNORECASE)
_FMC_SECTION_ID_RE = re.compile(r'-AD-2\.22\.\d+$')
_FMC_CODE_CONTEXT_RE = re.compile(
    r'(?:\bSSR\s+code|\bcode|\bselect(?:ing)?|\bdisplaying|\bsquawking)'
    r'\s+(?:SSR\s+)?(?:code\s+)?(\d{4})\b', re.IGNORECASE)
_FMC_PAREN_CODE_RE = re.compile(r'\(\s*(\d{4})\b[^)]*\)')
# The listening frequency follows "listening watch ... on" in the same
# paragraph. The final "ceases to maintain a listening watch" sentence has no
# "on", so it is not read as a second frequency.
_FMC_LISTENING_FREQUENCY_RE = re.compile(
    r'listening\s+watch\s+(?:only\s+)?on\b.{0,200}?(\d{3}\.\d{3})',
    re.IGNORECASE | re.DOTALL)

# fmcs.json is additive: every printed code stays, including a second code
# with its own frequency and a code repeated on another aerodrome's page.
FMC_FILE = 'fmcs.json'
FMC_FAILURES_FILE = 'fmc_failures.json'
_FMC_SECTION_NUMBER_RE = re.compile(r'-AD-2\.22\.(\d+)$')
_FMC_CLAUSE_SPLIT_RE = re.compile(r'(?<=[.;])\s+')
_FMC_FREQUENCY_RE = re.compile(r'\b\d{3}\.\d{3}\b')
_FMC_SELECT_RE = re.compile(r'\bselect(?:ing)?\b', re.IGNORECASE)
_FMC_BOUNDARY_RE = re.compile(
    r'\b\d{6}[NS]\b|\b\d{7}[EW]\b|arc of a circle', re.IGNORECASE)
_FMC_AREA_RE = re.compile(
    r'\barea\b|\bwithin a \d+ NM radius\b', re.IGNORECASE)

# Records whose chart frequency James checked against the CAA 1:500 000 chart
# (E8d). The chart values and MATCH/DIFFER/NONE kinds live in
# tests/test_frequency_annotations.py; that test asserts this set equals the
# checked evidence, so the two cannot drift. Records outside the set still get
# the rule's frequency, but ``frequency_verified`` stays False.
CHART_VERIFIED_RECORDS = frozenset(
    ['LONDON GATWICK CTA', 'BRIZE NORTON CTR', 'LONDON/CITY CTA']
    + [f'BIRMINGHAM CTA {n}' for n in range(1, 11)]
    + [f'LONDON LUTON CTA {n}' for n in range(1, 10)]
    + [f'BRISTOL CTA {n}' for n in range(1, 9)]
    + [f'FARNBOROUGH CTA {n}' for n in range(1, 10)]
    + [f'LONDON STANSTED CTA {n}' for n in range(1, 5)]
    + [f'CARDIFF CTA {n}' for n in range(1, 9)]
    + [f'MANCHESTER CTA {n}' for n in range(1, 7)]
    + ['CHANNEL ISLANDS CTA 1 NORTH', 'CHANNEL ISLANDS CTA 1 SOUTH',
       'CHANNEL ISLANDS CTA 2', 'CHANNEL ISLANDS TMA NORTH',
       'CHANNEL ISLANDS TMA SOUTH']
    + [f'BERRY HEAD CTA {n}' for n in (1, 2, 8)]
    + [f'COTSWOLD CTA {n}' for n in (1, 3, 8, 9, 11, 12, 13)]
    + [f'SEVERN CTA {n}' for n in (1, 2)]
    + [f'DAVENTRY CTA {n}' for n in (1, 2, 3, 9, 10, 12, 18, 19, 21, 25)]
    + [f'CLACTON CTA {n}' for n in (5, 10, 11)]
    + [f'WORTHING CTA {n}' for n in (1, 2, 3, 4, 5, 7)]
    + ['MIDLANDS CTA']
    + [f'PORTSMOUTH CTA {n}'
       for n in (1, 2, 3, 4, 5, 6, 10, 11, 12, 13, 16, 17, 18)]
    + [f'STRUMBLE CTA {n}' for n in (3, 4)])

# Chart-specific AD 2 CTR rules (overrides, verified flags, primary-squawk
# only) were removed in E19; the full table and its rules are preserved in
# ~/caa-map/trial-new/e19-chart-rules.txt and belong in caa-map.


_FIR_UIR_NAME_RE = re.compile(r'^(LONDON|SCOTTISH)\s+(?:FIR|UIR)$')


def _route(name: str) -> typing.Optional[str]:
    """
    The caa-map file a record belongs to, from the keyword in its name.

    ``TMA`` goes to ``tma``, ``CTR`` to ``ctrs`` and ``CTA`` to ``ctas``.
    The London and Scottish FIR/UIR records go to ``FIR_UIR``; other
    FIR/UIR/OCA names (for example SHANWICK OCEANIC FIR and OCA) return
    ``None``. A name matching more than one keyword is ambiguous and raises.
    """
    if _FIR_UIR_NAME_RE.match(name):
        return 'FIR_UIR'
    found = [keyword for keyword in _KEYWORDS
             if re.search(r'\b' + keyword + r'\b', name)]
    if len(found) > 1:
        raise ValueError(
            f'{name}: ambiguous airspace type: {", ".join(found)}')
    return found[0] if found else None


def _normalise_limit(text: typing.Any, name: str) -> str:
    """
    Whitespace-normalised printed limit with only ``FL 195`` -> ``FL195``.
    """
    if not isinstance(text, str) or not text.strip():
        raise ValueError(f'{name}: missing or invalid vertical limit {text!r}')
    value = re.sub(r'\s+', ' ', text).strip()
    match = _FL_RE.match(value)
    if match is not None:
        value = f'FL{match.group(1)}'
    return value


def _class(value: typing.Any, name: str) -> str:
    """
    The band's single-letter airspace class, A to G.
    """
    if not isinstance(value, str) or _CLASS_RE.match(value) is None:
        raise ValueError(f'{name}: invalid class {value!r}')
    return value


def _parse_frequency(text: typing.Any, name: str) -> float:
    """
    Printed frequency to MHz as a float. Accepts a trailing ``MHz`` unit
    (used by the BRIZE NORTON CTR rows).
    """
    if not isinstance(text, str):
        raise ValueError(f'{name}: unparseable frequency {text!r}')
    match = _FREQUENCY_RE.match(text.strip())
    if match is None:
        raise ValueError(f'{name}: unparseable frequency {text!r}')
    return float(match.group(1))


def _frequencies(record: typing.Mapping[str, typing.Any]) -> typing.List[float]:
    """
    Every distinct frequency in document order, as MHz floats.
    """
    values = []
    for unit in record.get('units') or []:
        for text in unit.get('frequencies') or []:
            value = _parse_frequency(text, record['name'])
            if value not in values:
                values.append(value)
    return values


def _frequency(record: typing.Mapping[str, typing.Any]) -> typing.Union[float, str]:
    """
    The first unit's first frequency, or ``''`` when there is none.
    """
    units = record.get('units') or []
    if units and units[0].get('frequencies'):
        return _parse_frequency(units[0]['frequencies'][0], record['name'])
    return ''


# Annotations that mark a frequency as a secondary channel. Only these two
# phrases are excluded; "As directed", "directed by ATC", DOC and notes are
# operational descriptions and stay eligible.
SECONDARY_FREQUENCY_MARKERS = ('instructed by atc', 'emergency')


def _is_secondary_frequency(annotation: typing.Optional[str]) -> bool:
    text = (annotation or '').lower()
    return any(marker in text for marker in SECONDARY_FREQUENCY_MARKERS)


def _is_note_reference(annotation: typing.Optional[str]) -> bool:
    """
    True for an annotation that is only a note reference, such as ``(Note 1)``.
    """
    return _BARE_NOTE_RE.match((annotation or '').strip()) is not None


def _doc_nm(annotation: typing.Optional[str]) -> float:
    """
    The DOC range in nautical miles from an annotation, or ``0.0``.
    """
    match = _DOC_RE.search(annotation or '')
    return float(match.group(1)) if match is not None else 0.0


def _unit_frequencies(record: typing.Mapping[str, typing.Any],
                      unit: typing.Mapping[str, typing.Any]
                      ) -> typing.List[typing.Tuple[str, typing.Optional[str]]]:
    """
    A unit's printed frequencies paired with their annotations.
    """
    frequencies = unit.get('frequencies') or []
    annotations = unit.get('frequency_annotations')
    if annotations is None:
        annotations = [None] * len(frequencies)
    if len(annotations) != len(frequencies):
        raise ValueError(
            f'{record["name"]}: frequency_annotations is not aligned with '
            'frequencies')
    return list(zip(frequencies, annotations))


def select_frequency(
        record: typing.Mapping[str, typing.Any]
) -> typing.Tuple[str, str, bool]:
    """
    Choose one frequency for an ENR-2.1 record and report its annotation.

    The pick is the first non-secondary frequency in the first unit that has
    one. A frequency is secondary when its annotation contains one of
    :data:`SECONDARY_FREQUENCY_MARKERS` (case-insensitive); nothing else is
    excluded. If every frequency is secondary the very first frequency is
    used. A record with no frequency returns ``('', '', False)``.

    ``ambiguous`` is True when the record has more than one distinct
    non-secondary frequency across all its units.

    :return: ``(printed_frequency, annotation_or_"", ambiguous)``.
    """
    units = record.get('units') or []
    picked = None
    non_secondary = []

    for unit in units:
        for text, annotation in _unit_frequencies(record, unit):
            value = _parse_frequency(text, record['name'])
            if _is_secondary_frequency(annotation):
                continue
            if value not in non_secondary:
                non_secondary.append(value)
            if picked is None:
                picked = (text, annotation or '')

    if picked is None:
        for unit in units:
            for text, annotation in _unit_frequencies(record, unit):
                _parse_frequency(text, record['name'])
                picked = (text, annotation or '')
                break
            if picked is not None:
                break

    if picked is None:
        return '', '', False
    return picked[0], picked[1], len(non_secondary) > 1


def chart_frequency(
        record: typing.Mapping[str, typing.Any]
) -> typing.Tuple[typing.Optional[float], str]:
    """
    The frequency the CAA 1:500 000 chart prints for an ENR-2.1 record.

    Derived from James's E8d chart check (109 records reproduce) and applied to
    every record:

    * Only the first unit counts. If its name ends with ``ACC`` the chart
      prints nothing, because area-control frequencies are not chart labels.
    * Within that unit, secondary frequencies (see
      :data:`SECONDARY_FREQUENCY_MARKERS`) and bare note references such as
      ``(Note 1)`` are skipped; a note-only row is a conditional or backup
      channel.
    * The remaining frequency with the largest ``DOC ... NM`` coverage wins;
      ties keep document order. With no DOC annotation the first candidate
      wins.

    :return: ``(MHz float or None, annotation_or_"")``. ``None`` means the
        chart prints no frequency for the record.
    """
    units = record.get('units') or []
    if not units:
        return None, ''

    unit = units[0]
    if (unit.get('name') or '').strip().upper().endswith(' ACC'):
        return None, ''

    candidates = [
        (text, annotation)
        for text, annotation in _unit_frequencies(record, unit)
        if not _is_secondary_frequency(annotation)
        and not _is_note_reference(annotation)
    ]
    if not candidates:
        return None, ''

    widest = max(_doc_nm(annotation) for _, annotation in candidates)
    for text, annotation in candidates:
        if _doc_nm(annotation) == widest:
            return _parse_frequency(text, record['name']), annotation or ''
    return None, ''


def _boundary(record: typing.Mapping[str, typing.Any],
              boundaries: typing.Mapping[str, typing.Mapping[str, typing.Any]]
              ) -> typing.Tuple[typing.List[dict], typing.List[str]]:
    """
    The closed point ring and exclusions for a record, from parse_boundaries.
    """
    name = record['name']
    parsed = boundaries.get(name)
    if parsed is None:
        raise ValueError(f'{name}: missing boundary')
    points = parsed.get('points')
    if not points:
        raise ValueError(f'{name}: empty boundary')
    return points, list(parsed.get('exclusions') or [])


def _cleaned_boundary_text(text: typing.Any) -> str:
    """
    A record's lateral-limit text with all whitespace runs collapsed.
    """
    return re.sub(r'\s+', ' ', str(text or '')).strip()


def _enr_failure(record: typing.Mapping[str, typing.Any],
                 message: str) -> dict:
    """
    One ``enr_failures.json`` entry for a record whose boundary did not parse.
    """
    return {
        'name': record['name'],
        'row_id': record.get('row_id'),
        'error': message,
        'boundary_text': _cleaned_boundary_text(record.get('boundary_text')),
    }


def _normalise_name(name: str) -> str:
    """
    Case- and spacing-insensitive form used to detect duplicate airspace names.
    """
    return ' '.join(name.split()).upper()


_CTR_SUFFIXES = frozenset(('NORTH', 'SOUTH', 'EAST', 'WEST'))


def _ad2_target(designation: str) -> typing.Optional[str]:
    """
    ``'ctrs'`` for a CTR, ``'atzs'`` for an ATZ, else None.

    A CTR designation either ends in ``CTR`` or carries a number or compass
    suffix after it: ``EAST MIDLANDS CTR 1``, ``FARNBOROUGH CTR 2``,
    ``SOUTHEND CTR 3``, ``CHANNEL ISLANDS CTR NORTH``. A name whose suffix is
    anything else keeps its printed name but is not a CTR, so ``LONDON CTR
    TMZ`` (a TMZ) and ``HAWARDEN RMZ 1`` stay unexported.
    """
    words = designation.split()
    if not words:
        return None
    word = words[-1].upper()
    if word == 'CTR':
        return 'ctrs'
    if word == 'ATZ':
        return 'atzs'
    if (len(words) > 1 and words[-2].upper() == 'CTR'
            and (word.isdigit() or word in _CTR_SUFFIXES)):
        return 'ctrs'
    return None


_AD2_TMZ_RMZ_RE = re.compile(
    r'(?<![A-Za-z0-9])(TMZ|RMZ)(?:\s+\d+)?\s*$', re.IGNORECASE)


def _ad2_tmz_rmz_target(designation: str) -> typing.Optional[str]:
    """
    ``'tmz'`` or ``'rmz'`` for an AD 2.17 TMZ/RMZ designation, else None.

    The designation must end in ``TMZ``/``RMZ``, optionally followed by a
    number (``LONDON CTR TMZ``, ``LONDON STANSTED TMZ 1``, ``HAWARDEN RMZ 3``).
    A flying zone or any other row returns None.
    """
    match = _AD2_TMZ_RMZ_RE.search(designation)
    if match is None:
        return None
    return 'tmz' if match.group(1).upper() == 'TMZ' else 'rmz'


def _single_class(text: str, name: str) -> str:
    """
    The one airspace class printed in an AD 2.17 class cell.

    A CTR may print more than one class (for example ``D`` and ``G``); that is
    ambiguous for this export and raises instead of silently picking one.
    """
    values = [value.upper() for value in _CLASS_SPLIT_RE.split(text or '')
              if value]
    if len(values) != 1:
        found = values if values else [text]
        raise ValueError(
            f'{name}: expected one airspace class, found {found!r}')
    if _CLASS_RE.match(values[0]) is None:
        raise ValueError(f'{name}: invalid class {values[0]!r}')
    return values[0]


def _ad2_boundary_text(airspace: typing.Any) -> str:
    """
    The lateral-limit text after the designation line of an Airspace object.
    """
    raw = airspace.data[0]
    parts = raw.split('\n', 1)
    if len(parts) != 2 or not parts[1].strip():
        raise ValueError(f'{airspace.designation}: missing lateral limits')
    return parts[1].strip()


def _ad2_limits(airspace: typing.Any, name: str) -> typing.Tuple[str, str]:
    """
    The AD 2.17 upper/lower limits, normalised by the ENR-2.1 limit formatter.
    """
    text = airspace.data[1] if len(airspace.data) > 1 else ''
    text = ' '.join(str(text or '').split())
    upper = _UPPER_LIMIT_RE.search(text)
    lower = _LOWER_LIMIT_RE.search(text)
    if upper is None or lower is None:
        raise ValueError(f'{name}: missing vertical limit')
    return (_normalise_limit(upper.group(1), name),
            _normalise_limit(lower.group(1), name))


def _ad2_icao(filename: str) -> str:
    """
    The ICAO code in an AD-2 page filename, or ``''`` when it has none.
    """
    match = _AD2_FILENAME_RE.match(filename)
    return match.group(1).upper() if match is not None else ''


def _airfield_section(airfield: typing.Any, phrase: str) -> typing.Optional[dict]:
    """
    The AD 2 section whose printed heading contains ``phrase``.

    Headings are compared as normalised text, not by section number, so a
    changed or renumbered section is still found by what it says.
    """
    wanted = ' '.join(phrase.replace('\xa0', ' ').split()).lower()
    for entry in airfield.data.values():
        heading = ' '.join(
            str(entry.get('heading') or '').replace('\xa0', ' ').split())
        if wanted in heading.lower():
            return entry
    return None


def _airfield_rows(airfield: typing.Any, phrase: str) -> typing.List[list]:
    """The table rows of the section whose heading contains ``phrase``."""
    section = _airfield_section(airfield, phrase)
    return list((section or {}).get('data') or [])


def _airfield_name(airfield: typing.Any) -> str:
    """
    The aerodrome name as printed, title-cased only when the eAIP is all caps.
    """
    section = _airfield_section(airfield, 'AERODROME LOCATION INDICATOR')
    text = str((section or {}).get('raw') or '').replace('\xa0', ' ')
    parts = re.split(r'[—–]', text, maxsplit=1)
    name = ' '.join(parts[1].split()) if len(parts) > 1 else ''
    if name and name == name.upper():
        name = name.title()
    return name


def _airfield_name_source(airfield: typing.Any) -> typing.Optional[str]:
    """
    The AD 2.1 name exactly as printed, before any title-casing.

    Only runs of whitespace are collapsed; case and punctuation are kept.
    """
    section = _airfield_section(airfield, 'AERODROME LOCATION INDICATOR')
    text = str((section or {}).get('raw') or '').replace('\xa0', ' ')
    parts = re.split(r'[—–]', text, maxsplit=1)
    name = ' '.join(parts[1].split()) if len(parts) > 1 else ''
    return name or None


def _cell_text(value: typing.Any) -> str:
    """Table-cell text with runs of whitespace collapsed to single spaces."""
    return ' '.join(str(value).replace('\xa0', ' ').split())


def _airfield_services(airfield: typing.Any) -> typing.List[dict]:
    """
    Every AD 2.18 row in printed order.

    ``designation`` is the printed service-designation column carried down over
    blank rows. ``frequency`` is the frequency cell as printed (whitespace
    collapsed) and ``frequency_mhz`` is the first ``xxx.xxx`` in it as MHz, or
    ``None`` when the cell prints no frequency. ``hours`` and ``remarks`` are
    the printed columns 6 and 7.
    """
    services = []
    designation = ''
    for row in _airfield_rows(airfield, 'COMMUNICATION FACILITIES'):
        if not any(str(cell).strip() for cell in row):
            continue
        if len(row) != 7:
            raise ValueError(
                f'AD 2.18 row has {len(row)} cells, expected 7')
        if str(row[0]).strip():
            designation = _cell_text(row[0])
        frequency = _cell_text(row[2])
        match = _SERVICE_FREQUENCY_RE.search(frequency)
        frequency_mhz = float(match.group(0)) if match is not None else None
        services.append({
            'designation': designation,
            'callsign': _cell_text(row[1]),
            'frequency': frequency,
            'frequency_mhz': frequency_mhz,
            'remarks': _cell_text(row[6]),
            'hours': _cell_text(row[5]),
        })
    return services


def _instrument_approach_charts(
        airfield: typing.Any) -> typing.Optional[typing.List[str]]:
    """
    The AD 2.24 subsection 8 instrument approach chart titles, in printed order.

    Subsection 8 also holds procedure coding tables, SBAS coding data and
    visual approach profiles; only titles that start with ``INSTRUMENT
    APPROACH CHART`` are charts and are returned. ``[]`` means the section was
    read and has no such chart. ``None`` means the section is missing or its
    title/chart-identifier pairs cannot be read.
    """
    section = _airfield_section(airfield, 'CHARTS RELATED TO AN AERODROME')
    if section is None:
        return None
    rows = section.get('data')
    if not isinstance(rows, list) or len(rows) % 2:
        return None
    titles = []
    for index in range(0, len(rows), 2):
        title_row = rows[index]
        identifier_row = rows[index + 1]
        if len(title_row) != 1 or len(identifier_row) != 1:
            return None
        match = _CHART_ID_RE.search(str(identifier_row[0]))
        if match is None:
            return None
        if match.group(1) != '8':
            continue
        title = _cell_text(title_row[0])
        if title.upper().startswith(_INSTRUMENT_APPROACH_CHART_PREFIX):
            titles.append(title)
    return titles


def _decimal_degrees(degrees: str, minutes: str, seconds: str,
                     direction: str) -> float:
    """DMS as printed (``510853N``) to signed WGS84 decimal degrees."""
    value = int(degrees) + int(minutes) / 60 + float(seconds) / 3600
    return -value if direction in ('S', 'W') else value


def _point(value: typing.Any) -> typing.Optional[typing.Dict[str, float]]:
    """The first printed DMS coordinate pair as WGS84 decimal degrees."""
    match = _POINT_RE.search(str(value or ''))
    if match is None:
        return None
    return {
        'lat': _decimal_degrees(*match.groups()[:4]),
        'lng': _decimal_degrees(*match.groups()[4:]),
    }


def _airfield_light_beacon(airfield: typing.Any) -> typing.Optional[dict]:
    """
    The AD 2.15 aerodrome beacon, or ``None`` when the cell prints a dash.

    ``type`` is the printed ``ABN`` (aerodrome beacon) or ``IBN``
    (identification beacon). ``location`` is WGS84 decimal degrees or
    ``None`` when the cell prints no coordinate. ``characteristics`` is the
    remaining text with the printed trailing full stop removed; ``hours`` is
    the first line that starts with an hours code (``HN``, ``H24``, ``HJ``),
    as printed, or ``None``.
    """
    for row in _airfield_rows(airfield, 'OTHER LIGHTING'):
        if len(row) < 3 or 'ABN/IBN' not in _cell_text(row[1]).upper():
            continue
        cell = str(row[2]).replace('\xa0', ' ')
        if _cell_text(cell).upper() in ('', '-', 'NIL'):
            return None
        lines = [line for line in (_cell_text(part)
                                   for part in cell.split('\n')) if line]
        if not lines:
            return None
        match = re.match(r'^(ABN|IBN)\s*:?\s*(.*)$', lines[0], re.IGNORECASE)
        if match is None:
            return None
        rest = match.group(2)
        location = _point(rest)
        if location is not None:
            rest = _POINT_RE.sub('', rest, count=1)
        characteristics = [rest] if rest.strip() else []
        hours = None
        for line in lines[1:]:
            if hours is None and _BEACON_HOURS_RE.match(line):
                hours = line
            else:
                characteristics.append(line)
        text = _cell_text(' '.join(characteristics))
        if text.endswith('.'):
            text = text[:-1]
        return {
            'type': match.group(1).upper(),
            'location': location,
            'characteristics': text,
            'hours': hours,
        }
    return None


def _airfield_location(airfield: typing.Any) -> typing.Dict[str, float]:
    """ARP latitude and longitude in decimal degrees from AD 2.2."""
    for row in _airfield_rows(airfield, 'AERODROME GEOGRAPHICAL'):
        if len(row) < 3 or 'ARP coordinates' not in row[1]:
            continue
        lat = re.search(r'Lat:\s*(\d{2})(\d{2})(\d{2}(?:\.\d+)?)([NS])',
                        row[2])
        lng = re.search(r'Long:\s*(\d{3})(\d{2})(\d{2}(?:\.\d+)?)([EW])',
                        row[2])
        if lat is not None and lng is not None:
            return {
                'lat': _decimal_degrees(*lat.groups()),
                'lng': _decimal_degrees(*lng.groups()),
            }
        break
    raise ValueError('AD 2.2 ARP coordinates missing or unparseable')


def _elevation_ft(value: str) -> typing.Optional[int]:
    """
    The first elevation printed in AD 2.2, in feet.

    The eAIP prints feet as ``203 FT``; metres are converted if a page ever
    uses them.
    """
    match = re.search(r'(-?\d+)\s*(FT|M)\b', value or '', re.IGNORECASE)
    if match is None:
        return None
    number = int(match.group(1))
    if match.group(2).upper() == 'M':
        number = round(number * 3.28084)
    return number


def _airfield_elevation(airfield: typing.Any) -> typing.Optional[int]:
    """The aerodrome reference elevation in feet from AD 2.2."""
    for row in _airfield_rows(airfield, 'AERODROME GEOGRAPHICAL'):
        if len(row) >= 3 and re.search(r'\bElevation\b', row[1],
                                       re.IGNORECASE):
            return _elevation_ft(row[2])
    return None


def _airfield_type(airfield: typing.Any) -> typing.Optional[str]:
    """The aerodrome type when an AD 2.2 row states one, else ``None``."""
    for row in _airfield_rows(airfield, 'AERODROME GEOGRAPHICAL'):
        if len(row) < 3:
            continue
        label = ' '.join(str(row[1]).split()).lower().rstrip(':')
        if 'aerodrome type' in label or label == 'type of aerodrome':
            value = ' '.join(str(row[2]).split())
            return None if value in ('', '-', 'NIL') else value
    return None


def _airfield_frequencies(airfield: typing.Any) -> typing.List[dict]:
    """
    AD 2.18 frequency rows in printed order.

    ``service`` is the printed service-designation column carried down over
    blank rows (for example ``APP``); ``frequency`` is the first ``xxx.xxx``
    printed in the frequency cell. Frequencies mentioned only in remarks are
    not separate service rows.
    """
    frequencies = []
    service = ''
    for row in _airfield_rows(airfield, 'COMMUNICATION FACILITIES'):
        if len(row) < 3:
            continue
        if str(row[0]).strip():
            service = ' '.join(str(row[0]).split())
        match = re.search(r'\d{3}\.\d{3}', str(row[2]))
        if match is not None:
            frequencies.append({
                'service': service,
                'frequency': match.group(0),
            })
    return frequencies


def _runway_dimensions(value: str) -> typing.Tuple[
        typing.Optional[int], typing.Optional[int]]:
    """Runway length and width in metres, with either side ``None`` if absent."""
    text = ' '.join(str(value).split())
    if text in ('', '-', 'NIL'):
        return None, None
    match = re.search(r'(\d+)\s*x\s*(\d+)\s*M\b', text, re.IGNORECASE)
    if match is not None:
        return int(match.group(1)), int(match.group(2))
    match = re.search(r'(\d+)\s*x\s*-\s*M\b', text, re.IGNORECASE)
    if match is not None:
        return int(match.group(1)), None
    raise ValueError(f'unparseable runway dimensions {value!r}')


def _runway_surface(value: str) -> typing.Optional[str]:
    """The printed runway surface, or ``None`` for a dash or blank."""
    text = re.sub(r'^\s*RWY surface:\s*', '', str(value), flags=re.IGNORECASE)
    text = re.split(r'\b(?:SWY surface:|PCR)\b', text, maxsplit=1)[0]
    for line in text.split('\n'):
        surface = ' '.join(line.split())
        if not surface:
            continue
        if surface.upper() in ('-', 'NIL'):
            return None
        return surface
    return None


def _runway_bearing(value: str) -> typing.Optional[float]:
    """The printed true bearing in degrees true, or ``None`` for a dash."""
    text = _cell_text(value).replace('°', '')
    if text.upper() in ('', '-', 'NIL'):
        return None
    return float(text)


def _airfield_runways(airfield: typing.Any) -> typing.List[dict]:
    """AD 2.12 runway rows as printed, with missing values set to ``None``."""
    runways = []
    rows = _airfield_rows(airfield, 'RUNWAY PHYSICAL')
    for row in rows[2:]:
        if len(row) < 4 or not str(row[0]).strip():
            continue
        length_m, width_m = _runway_dimensions(row[2])
        runways.append({
            'designator': ' '.join(str(row[0]).split()),
            'length_m': length_m,
            'width_m': width_m,
            'surface': _runway_surface(row[3]),
            'true_bearing_deg': _runway_bearing(row[1]),
            'threshold': _point(row[4] if len(row) > 4 else ''),
        })
    return runways


def _airfield_record(html: str, source: str) -> dict:
    """One airfields.json record from one saved AD 2 page."""
    import eaip

    airfield = eaip.get_airfield_from_raw_html(html, _AD2_EAIP_DATE)
    elevation_ft = _airfield_elevation(airfield)
    if elevation_ft is None:
        raise ValueError('AD 2.2 aerodrome elevation missing or unparseable')
    frequencies = _airfield_frequencies(airfield)
    services = _airfield_services(airfield)
    record = {
        'id': str(airfield.icao).upper(),
        'name': _airfield_name(airfield),
        'location': _airfield_location(airfield),
        'elevation_ft': elevation_ft,
        'frequencies': frequencies,
        'runways': _airfield_runways(airfield),
        'light_beacon': _airfield_light_beacon(airfield),
    }
    aerodrome_type = _airfield_type(airfield)
    if aerodrome_type is not None:
        record['aerodrome_type'] = aerodrome_type
    record['source'] = source
    # Compatibility only: caa-map's old airfields.json keys. They repeat the
    # first printed frequency and elevation_ft, not a chart choice.
    record['frequency'] = frequencies[0]['frequency'] if frequencies else ''
    record['elevation'] = elevation_ft
    record['services'] = services
    record['instrument_approach_charts'] = _instrument_approach_charts(
        airfield)
    record['vdf'] = any(
        _VDF_RE.search(service['remarks']) for service in services)
    record['name_source'] = _airfield_name_source(airfield)
    return record


def export_airfields(
        pages: typing.Mapping[str, str],
        source: str = _AIRFIELDS_SOURCE,
) -> typing.List[dict]:
    """
    Export one record per saved AD 2 page, sorted by ICAO code.

    Coordinates are WGS84 decimal degrees, lengths and widths metres, the
    elevation feet and ``true_bearing_deg`` degrees true. Frequency strings
    keep the printed ``xxx.xxx`` form. ``service`` is the AD 2.18
    service-designation column carried down over blank rows. A page that
    cannot be parsed is left out; AD 2 page failures are reported by the
    AD 2.17 export.
    """
    records = []
    for filename in sorted(pages):
        try:
            records.append(_airfield_record(pages[filename], source))
        except Exception:  # noqa: BLE001 - the AD 2.17 export reports failures
            continue
    return sorted(records, key=lambda record: record['id'])


def write_airfields_file(
        pages: typing.Mapping[str, str],
        out_dir: str,
        source: str = _AIRFIELDS_SOURCE,
) -> typing.List[dict]:
    """
    Write ``airfields.json`` from saved AD 2 pages and return its records.

    The file uses UTF-8 and one-space indentation; the directory is created if
    needed.
    """
    records = export_airfields(pages, source=source)
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, 'airfields.json'), 'w',
              encoding='utf-8') as handle:
        json.dump(records, handle, ensure_ascii=False, indent=1)
    return records


def _fmc_section_text(html: str) -> str:
    """
    The whitespace-normalised AD 2.22 Frequency Monitoring Code section.

    The section is found by the heading text (``Frequency Monitoring Code``,
    optionally followed by ``(FMC)``), not by its changing subsection number.
    Amendment markup is removed first, so deleted codes and text are absent.
    """
    soup = remove_noncurrent_amendments(
        BeautifulSoup(html, 'html.parser'))
    sections = []
    for heading in soup.find_all(['h4', 'h5', 'h6']):
        heading_text = ' '.join(heading.get_text(' ', strip=True).split())
        if _FMC_HEADING_RE.search(heading_text) is None:
            continue
        section = heading.find_parent('div', id=_FMC_SECTION_ID_RE)
        if section is None:
            section = heading.parent
        sections.append(
            ' '.join(section.get_text(' ', strip=True).split()))
    return ' '.join(sections)


def _fmc_codes(text: str) -> typing.List[str]:
    """
    Every four-digit code named in the FMC section, in printed order.

    Only code contexts (``SSR code``, ``code``, ``select``, ``displaying``,
    ``squawking``) and a code in parentheses count, so heights, radii, years
    and frequencies elsewhere in the section are not mistaken for squawks.
    """
    found = []
    for pattern in (_FMC_CODE_CONTEXT_RE, _FMC_PAREN_CODE_RE):
        for match in pattern.finditer(text):
            found.append((match.start(1), match.group(1)))
    codes = []
    for _, code in sorted(found):
        if code not in codes:
            codes.append(code)
    return codes


def _fmc_applies_to_ctr(text: str) -> bool:
    """
    Whether an FMC section's named airspace includes the page's CTR.

    A section that names a CTA but no CTR is limited to that CTA, so it does
    not apply to the CTR; EGLF prints 4572 for Farnborough CTA 8 and 9 only.
    Sections that name a CTR, or only ``controlled airspace``/``Class D``,
    apply to the aerodrome's CTRs.
    """
    has_cta = re.search(r'\bCTA\b', text, re.IGNORECASE) is not None
    has_ctr = re.search(r'\bCTR\b', text, re.IGNORECASE) is not None
    return not (has_cta and not has_ctr)


def _fmc_listening_frequency(text: str) -> typing.Union[float, str]:
    """
    The one frequency printed after ``listening watch ... on``, or ``''``.

    A section that prints no listening frequency, or more than one distinct
    one, is ambiguous for the chart and returns ``''``.
    """
    values = []
    for match in _FMC_LISTENING_FREQUENCY_RE.finditer(text):
        value = float(match.group(1))
        if value not in values:
            values.append(value)
    return values[0] if len(values) == 1 else ''


def _ad2_fmc_frequency(html: str) -> typing.Union[float, str]:
    """
    The FMC listening frequency for an AD-2 page, or ``''``.

    Only the Frequency Monitoring Code section counts, and only when the
    section applies to the page's CTR (the same test as the squawk).
    """
    text = _fmc_section_text(html)
    if not text or not _fmc_applies_to_ctr(text):
        return ''
    return _fmc_listening_frequency(text)


def _ad2_fmc_squawks(html: str) -> typing.Tuple[str, str]:
    """
    The chart squawk and the printed eAIP codes for an AD-2 page.

    The codes come only from the Frequency Monitoring Code section. One code
    gives ``(code, code)``. Two codes are used only when the section prints
    them as a slash pair or as a code with a parenthetical second code, such
    as ``7366 (7367 for student solo pilots)`` or ``5060/5067``; any other
    combination is ambiguous and blank. The chart value is the first
    (primary) code only, while the second value keeps the full printed pair.
    No code, or a section limited to airspace that excludes the CTR, gives
    ``('', '')``.
    """
    text = _fmc_section_text(html)
    if not text or not _fmc_applies_to_ctr(text):
        return '', ''
    codes = _fmc_codes(text)
    printed = ''
    if len(codes) == 1:
        printed = codes[0]
    elif len(codes) == 2:
        first, second = codes
        slash_pair = re.search(
            rf'\b{first}\s*/\s*{second}\b', text) is not None
        parenthetical = re.search(
            rf'\b{first}\s*\(\s*{second}\b', text) is not None
        if slash_pair or parenthetical:
            printed = f'{first}/{second}'
    return (printed.split('/')[0] if printed else ''), printed


def _ad2_fmc_squawk(html: str) -> str:
    """
    The chart (primary) FMC squawk for an AD-2 page, or ``''``.
    """
    return _ad2_fmc_squawks(html)[0]


def _fmc_section_entries(html: str) -> typing.List[dict]:
    """
    Every AD 2.22 Frequency Monitoring Code section as text and subsection.

    The heading is found by its words (``Frequency Monitoring Code``,
    optionally with ``(FMC)``), never by the changing section number. The
    printed heading is removed from ``text`` and all whitespace is collapsed;
    nothing else is changed. ``subsection`` is the number in the section
    ``div`` id (``7`` for ``...-AD-2.22.7``), or ``''`` when the id has none.
    Amendment markup is removed first, so deleted text is absent.
    """
    soup = remove_noncurrent_amendments(
        BeautifulSoup(html, 'html.parser'))
    entries = []
    for heading in soup.find_all(['h4', 'h5', 'h6']):
        heading_text = ' '.join(heading.get_text(' ', strip=True).split())
        if _FMC_HEADING_RE.search(heading_text) is None:
            continue
        section = heading.find_parent('div', id=_FMC_SECTION_ID_RE)
        if section is None:
            section = heading.parent
        text = ' '.join(section.get_text(' ', strip=True).split())
        if text.startswith(heading_text):
            text = text[len(heading_text):].strip()
        match = _FMC_SECTION_NUMBER_RE.search(section.get('id') or '')
        entries.append({
            'text': text,
            'subsection': match.group(1) if match is not None else '',
        })
    return entries


def _fmc_clauses(text: str) -> typing.List[str]:
    """The printed sentences of an FMC section, in page order."""
    return [clause.strip()
            for clause in _FMC_CLAUSE_SPLIT_RE.split(text) if clause.strip()]


def _fmc_frequency_strings(clause: str) -> typing.List[str]:
    """The distinct ``xxx.xxx`` frequencies printed in a clause, in order."""
    values = []
    for value in _FMC_FREQUENCY_RE.findall(clause):
        if value not in values:
            values.append(value)
    return values


_FMC_DASH_RE = re.compile(r'[\u2010-\u2015\u2212]')


def _fmc_boundary(text: str) -> typing.List[typing.Dict[str, float]]:
    """
    Parse the printed coordinate/arc boundary shape in an FMC record text.

    The shape starts at the first DMS coordinate and runs through the
    connected coordinate tokens, ``-`` separators (including typographic
    dashes) and ``thence ... arc of a circle ...`` phrases. Trailing prose
    after the last closed vertex is ignored; a missing start, an unclosed
    ring or any unrecognised gap is passed to :func:`parse_boundary` and
    raises :class:`BoundaryError` rather than guessing a polygon.
    """
    normalised = _FMC_DASH_RE.sub('-', text)
    start = _COORD_RE.search(normalised)
    if start is None:
        raise BoundaryError('no coordinate boundary printed')
    position = start.end()
    while True:
        while position < len(normalised) and normalised[position].isspace():
            position += 1
        if position >= len(normalised) or normalised[position] == '.':
            break
        if normalised[position] == '-':
            after_dash = position + 1
            while (after_dash < len(normalised)
                   and normalised[after_dash].isspace()):
                after_dash += 1
            coordinate = _COORD_RE.match(normalised, after_dash)
            if coordinate is not None:
                position = coordinate.end()
                continue
            arc = _ARC_RE.match(normalised, position)
            if arc is not None:
                position = arc.end()
                continue
            break
        arc = _ARC_RE.match(normalised, position)
        if arc is not None:
            position = arc.end()
            continue
        break
    shape = normalised[start.start():position].strip()
    return parse_boundary(shape)


def _fmc_inherited_clause(
        clauses: typing.List[str],
        index: int,
) -> typing.Optional[typing.Tuple[str, str]]:
    """
    The nearest earlier listening-watch clause and its one frequency.

    A code such as ``code 5067 ... fulfilling the above criteria`` has no
    frequency in its own sentence. The reference is explicit, so the nearest
    earlier ``listening watch`` clause is used when it prints exactly one
    distinct frequency. Any other result returns ``None``; no older clause is
    guessed.
    """
    for clause in reversed(clauses[:index]):
        if re.search(r'listening\s+watch', clause, re.IGNORECASE) is None:
            continue
        frequencies = _fmc_frequency_strings(clause)
        if len(frequencies) == 1:
            return clause, frequencies[0]
        return None
    return None


def export_fmcs(
        pages: typing.Mapping[str, str],
) -> typing.Tuple[typing.List[dict], typing.List[dict]]:
    """
    Export one record per aerodrome and printed AD 2.22 FMC code.

    Pages are read in filename order and codes in printed order. A record has
    ``icao``, ``code`` (four characters as printed, leading zeros kept),
    ``frequency`` (a list of ``xxx.xxx`` strings as printed), ``text`` (the
    applicability wording verbatim with whitespace collapsed, including the
    printed boundary when the clause has one), ``boundary`` (closed WGS84
    points when the printed coordinates/arcs form a valid shape, else None)
    and ``source`` (``'<ICAO> AD 2.22.<subsection>'``). Two codes in one clause
    give two records with the same frequency, text and boundary; a later
    independent clause keeps its own frequency and text. A code whose clause
    has no frequency inherits the nearest earlier listening-watch clause only
    when that clause prints exactly one frequency (the printed ``fulfilling
    the above criteria`` reference); otherwise it is a failure. No code is
    chosen as primary and the same code on different aerodromes is kept.
    Unparseable boundary/shape prose stays in ``text`` with ``boundary`` None
    and is reported in the failures list with reason
    ``boundary failed to parse: ...``; a section that prints no boundary or
    area prose simply has ``boundary`` None and is not a failure.

    Only the Frequency Monitoring Code section counts. A page without that
    section is not a failure. A section that prints no code, and any printed
    code that cannot be paired with one frequency, is returned as a failure
    with ``icao``, ``source``, ``code`` (``''`` for a whole section) and
    ``reason``; it is never silently skipped.

    :param pages: Mapping of AD-2 fixture filename to HTML text.
    :return: ``(records, failures)`` in filename and page order.
    """
    records = []
    failures = []
    for filename in sorted(pages):
        icao = _ad2_icao(filename)
        try:
            sections = _fmc_section_entries(pages[filename])
        except Exception as error:  # noqa: BLE001 - keep other pages
            failures.append({
                'icao': icao,
                'source': f'{icao} AD 2.22',
                'code': '',
                'reason': f'page failed to parse: {error}',
            })
            continue

        for section in sections:
            text = section['text']
            source = f'{icao} AD 2.22'
            if section['subsection']:
                source = f'{source}.{section["subsection"]}'
            codes = _fmc_codes(text)
            if not codes:
                failures.append({
                    'icao': icao,
                    'source': source,
                    'code': '',
                    'reason': 'Frequency Monitoring Code section printed '
                              'no code',
                })
                continue

            clauses = _fmc_clauses(text)
            selecting = [
                (index, clause) for index, clause in enumerate(clauses)
                if _FMC_SELECT_RE.search(clause) and _fmc_codes(clause)
            ]
            boundary_clauses = [
                clause for clause in clauses
                if _FMC_BOUNDARY_RE.search(clause)
                and not (_FMC_SELECT_RE.search(clause)
                         and _fmc_codes(clause))
            ]
            by_code = {}
            for index, clause in selecting:
                for code in _fmc_codes(clause):
                    by_code.setdefault(code, (clause, index))

            for code in codes:
                selected = by_code.get(code)
                if selected is None:
                    failures.append({
                        'icao': icao,
                        'source': source,
                        'code': code,
                        'reason': f'code {code} has no selecting clause '
                                  'with a frequency',
                    })
                    continue
                clause, index = selected

                frequencies = _fmc_frequency_strings(clause)
                record_text = clause
                if not frequencies:
                    inherited = (
                        _fmc_inherited_clause(clauses, index)
                        if re.search(r'above\s+criteria', clause, re.IGNORECASE)
                        else None)
                    if inherited is None:
                        failures.append({
                            'icao': icao,
                            'source': source,
                            'code': code,
                            'reason': f'code {code} has no frequency in its '
                                      'clause',
                        })
                        continue
                    record_text = f'{inherited[0]} {clause}'
                    frequencies = [inherited[1]]
                elif len(frequencies) > 1:
                    failures.append({
                        'icao': icao,
                        'source': source,
                        'code': code,
                        'reason': f'code {code} has {len(frequencies)} '
                                  'frequencies in its clause; not choosing '
                                  'one',
                    })
                    continue

                if (boundary_clauses
                        and _FMC_BOUNDARY_RE.search(record_text) is None
                        and _FMC_AREA_RE.search(record_text) is not None):
                    record_text = (record_text + ' '
                                   + ' '.join(boundary_clauses))

                boundary = None
                if (_FMC_BOUNDARY_RE.search(record_text) is not None
                        or _FMC_AREA_RE.search(record_text) is not None):
                    try:
                        boundary = _fmc_boundary(record_text)
                    except BoundaryError as error:
                        failures.append({
                            'icao': icao,
                            'source': source,
                            'code': code,
                            'reason': f'boundary failed to parse: {error}',
                        })
                records.append({
                    'icao': icao,
                    'code': code,
                    'frequency': list(frequencies),
                    'text': record_text,
                    'boundary': boundary,
                    'source': source,
                })

    return records, failures


def write_fmc_file(
        pages: typing.Mapping[str, str],
        out_dir: str,
) -> typing.Dict[str, list]:
    """
    Write ``fmcs.json`` and ``fmc_failures.json`` from saved AD-2 pages.

    Files use UTF-8 and one-space indentation; the directory is created if
    needed. A section or code that cannot be paired is written to the failures
    file, not raised, so the other output files still run.

    :param pages: Mapping of AD-2 fixture filename to HTML text.
    :param out_dir: Directory to write the files into.
    :return: ``{'fmcs': [...], 'failures': [...]}`` as from
        :func:`export_fmcs`.
    """
    records, failures = export_fmcs(pages)
    os.makedirs(out_dir, exist_ok=True)
    for filename, value in ((FMC_FILE, records),
                            (FMC_FAILURES_FILE, failures)):
        with open(os.path.join(out_dir, filename), 'w',
                  encoding='utf-8') as handle:
            json.dump(value, handle, ensure_ascii=False, indent=1)
    return {'fmcs': records, 'failures': failures}


# Fields that must agree before repeated AD 2.17 rows are collapsed to one.
# ``source`` is excluded: the same row is printed on each member aerodrome's
# page, so the page it came from legitimately differs.
_AD2_IDENTITY_FIELDS = {
    'ctrs': ('name', 'boundary', 'upper_limit', 'lower_limit', '_class'),
    'atzs': ('name', 'boundary'),
    'tmz_rmz': ('name', 'boundary', 'boundary_text', 'upper_limit',
                'lower_limit', '_class', 'frequency', 'remarks'),
}


def _ad2_difference(field: str, first: dict, second: dict) -> str:
    """
    One readable difference between two same-named AD 2.17 rows.
    """
    if field == 'boundary':
        return ('boundary differs ({} vs {} points)'.format(
            len(first.get('boundary') or []),
            len(second.get('boundary') or [])))
    return (f'{field} {first.get(field)!r} vs {second.get(field)!r}')


def _dedupe_ad2(entries: typing.List[dict], target: str) -> typing.List[dict]:
    """
    Collapse repeated AD 2.17 rows, or raise when they are not identical.

    The same row is printed on every member aerodrome's 2.17 page (for
    example CHANNEL ISLANDS CTR NORTH on the Alderney, Guernsey and Jersey
    pages). A repeated name is exported once, from the first page in filename
    order, only when the fields in :data:`_AD2_IDENTITY_FIELDS` all match. If
    they differ, nothing is picked: the differences are raised so the caller
    stops for a decision.
    """
    fields = _AD2_IDENTITY_FIELDS[target]
    seen = {}
    unique = []
    for entry in entries:
        key = _normalise_name(entry['name'])
        first = seen.get(key)
        if first is None:
            seen[key] = entry
            unique.append(entry)
            continue
        differences = [
            _ad2_difference(field, first, entry)
            for field in fields
            if first.get(field) != entry.get(field)
        ]
        if differences:
            raise ValueError(
                f'{entry["name"]}: repeated AD 2.17 rows differ ('
                + '; '.join(differences) + ') in '
                + f'{first.get("source", "?")} and '
                + f'{entry.get("source", "?")}; not picking one')
    return unique


def _fmc_frequency_string(value: typing.Any) -> str:
    """
    The FMC listening frequency as an ``xxx.xxx`` string, or ``''``.
    """
    if value == '' or value is None:
        return ''
    return f'{float(value):.3f}'


def _squawk_codes(printed: str) -> typing.List[str]:
    """
    The printed squawk codes in document order; empty when there are none.
    """
    return printed.split('/') if printed else []


def _fmc_names_ctr(text: str, name: str) -> bool:
    """
    Whether an FMC section names this exact CTR designation.

    Case, spacing and punctuation are ignored, so ``LONDON/CITY CTR`` matches
    ``London City CTR``. A section naming only a neighbouring CTR or a CTA
    does not qualify.
    """
    def tokens(value: str) -> str:
        return ' '.join(
            re.sub(r'[^a-z0-9]+', ' ', value.casefold()).split())

    return bool(text) and tokens(name) in tokens(text)


def _set_ad2_ctr_frequency_and_squawk(
        entry: dict,
        frequency: typing.Any,
        printed_squawk: str,
) -> None:
    """
    Set the eAIP frequency/squawk fields on an AD 2 CTR entry.

    ``frequency`` and ``squawk`` repeat the eAIP values for caa-map
    compatibility; ``squawk_codes`` keeps every printed code in order.
    """
    entry['frequency'] = _fmc_frequency_string(frequency)
    entry['frequency_eaip'] = entry['frequency']
    entry['squawk_eaip'] = printed_squawk
    entry['squawk_codes'] = _squawk_codes(printed_squawk)
    entry['squawk'] = printed_squawk


def _apply_shared_ctr_fmc(
        entries: typing.List[dict],
        members: typing.Mapping[str, typing.List[str]],
        fmc_pages: typing.Mapping[str, typing.Dict[str, typing.Any]],
) -> None:
    """
    Use FMC values for a shared CTR only from a page whose section names it.

    A CTR printed on more than one aerodrome page takes its frequency and
    squawk from the first member page in filename order whose AD 2.22 FMC
    section names that CTR. Sections that name only a neighbouring CTR or a
    CTA do not qualify. If no member page qualifies, both values stay blank;
    the eAIP is never guessed from another page.
    """
    for entry in entries:
        pages = list(dict.fromkeys(members.get(entry['name']) or []))
        if len(pages) < 2:
            continue
        chosen = None
        for icao in pages:
            page = fmc_pages.get(icao) or {}
            text = page.get('text') or ''
            if text and _fmc_names_ctr(text, entry['name']):
                chosen = page
                break
        if chosen is None:
            _set_ad2_ctr_frequency_and_squawk(entry, '', '')
        else:
            _set_ad2_ctr_frequency_and_squawk(
                entry, chosen['frequency'], chosen['squawk_eaip'])


def export_ad2_airspaces(
        pages: typing.Mapping[str, str]
) -> typing.Dict[str, typing.List[dict]]:
    """
    Export AD 2.17 CTR and ATZ rows from saved AD-2 pages.

    Pages are processed in filename order. A CTR is a designation ending in
    ``CTR`` or carrying a number or compass suffix after it, such as ``EAST
    MIDLANDS CTR 1`` or ``CHANNEL ISLANDS CTR NORTH``; its full printed name is
    kept. TMZ, RMZ and flying-zone rows (including ``LONDON CTR TMZ``) are not
    CTRs. A CTR entry has the same keys as an ENR-2.1 CTR entry plus
    ``squawk_eaip`` and ``squawk_codes``, but without ``frequency_on_chart``
    and ``frequency_verified``. ``frequency_eaip`` is the FMC listening
    frequency as an ``xxx.xxx`` string (``''`` when the section gives none or
    does not apply) and ``frequency`` repeats it for caa-map compatibility.
    ``squawk_eaip`` keeps every printed code (for example ``7366/7367``),
    ``squawk_codes`` lists them in printed order and ``squawk`` repeats
    ``squawk_eaip``. An ATZ entry has only ``name``, ``boundary`` and
    ``source``. ``source`` is ``'<ICAO> AD 2.17'``.

    TMZ and RMZ rows are also exported to ``tmz_rmz`` as new records with
    ``name``, ``upper_limit``, ``lower_limit``, ``_class``, ``frequency``
    (the page's AD 2.22 FMC listening frequency, as for CTRs, or ``''``),
    ``remarks``, ``boundary`` (closed WGS84 points, or None when the lateral
    text is not a shape), ``boundary_text`` (collapsed lateral-limit prose),
    ``tmz``/``rmz`` flags and ``source``. A TMZ/RMZ row whose boundary cannot
    be parsed keeps its prose in the record and is reported in
    ``tmz_rmz_failures``; it is not added to ``failures``. They remain in
    ``skipped`` with reason ``not a CTR or ATZ`` so skipped_airspaces.json is
    unchanged. Other rows, including a flying zone, are not exported.

    The same row can be printed on several member aerodromes' pages. Rows that
    share a name are exported once, from the first page in filename order, only
    when name, boundary points, upper limit, lower limit and class all match
    (ATZ rows have name and boundary only). If same-named rows differ, the
    differences are raised and nothing is picked. A CTR printed on more than
    one member page takes its FMC frequency and squawk only from the first
    member page whose AD 2.22 section names that CTR; a section naming only a
    neighbouring CTR or a CTA does not qualify, and if no member page names it
    both values stay blank.

    A page that cannot be parsed (including a page with no AD 2.17 table) is
    reported in ``skipped`` and ``failures`` under the fixture filename, with
    the ICAO taken from that filename. A bad 2.17 row does not stop the rest of
    the page: a row that is not a CTR or ATZ is reported in ``skipped``; a row
    whose boundary, limits or class cannot be parsed is reported in both
    ``skipped`` and ``failures`` under its designation, with the aerodrome
    ICAO. Invalid geometry is never repaired or guessed.

    :param pages: Mapping of fixture filename to AD-2 HTML text.
    :return: ``{'ctrs': [...], 'atzs': [...], 'tmz_rmz': [...],
        'tmz_rmz_failures': [...], 'skipped': [{'name', 'reason', 'icao'}],
        'failures': [{'name', 'reason', 'icao'}]}`` in filename and document
        order. Every failed page or CTR/ATZ row is in ``failures``; every
        skipped or failed row is in ``skipped``. TMZ/RMZ boundary failures
        are reported in ``tmz_rmz_failures`` instead.
    """
    result = {
        'ctrs': [], 'atzs': [], 'tmz_rmz': [], 'tmz_rmz_failures': [],
        'skipped': [], 'failures': [],
    }
    members = {}
    fmc_pages = {}

    def fail(name: str, reason: str, icao: str) -> None:
        result['skipped'].append({
            'name': name, 'reason': reason, 'icao': icao,
        })
        result['failures'].append({
            'name': name, 'reason': reason, 'icao': icao,
        })

    for filename in sorted(pages):
        try:
            import eaip
            from eaip.airspace import Airspace
            airfield = eaip.get_airfield_from_raw_html(
                pages[filename], _AD2_EAIP_DATE)
            icao = airfield.icao
            rows = airfield.data['2.17']['data'] or []
        except Exception as error:  # noqa: BLE001 - report the page by name
            fail(filename, f'page failed to parse: {error}',
                 _ad2_icao(filename))
            continue

        text = _fmc_section_text(pages[filename])
        frequency = _ad2_fmc_frequency(pages[filename])
        squawk, squawk_eaip = _ad2_fmc_squawks(pages[filename])
        fmc_pages[icao] = {
            'text': text,
            'frequency': _fmc_listening_frequency(text) if text else '',
            'squawk': squawk,
            'squawk_eaip': squawk_eaip,
        }
        for index, row in enumerate(rows[2:], start=3):
            designation = f'{filename} row {index}'
            try:
                if len(row) != 7:
                    raise ValueError(
                        f'expected 7 cells, found {len(row)}')

                airspace = Airspace(airfield, row)
                designation = ' '.join(str(airspace.designation).split())
                target = _ad2_target(designation)
                if target is None:
                    result['skipped'].append({
                        'name': designation,
                        'reason': 'not a CTR or ATZ',
                        'icao': icao,
                    })
                    zone_target = _ad2_tmz_rmz_target(designation)
                    if zone_target is not None:
                        boundary_text = _ad2_boundary_text(airspace)
                        upper_limit, lower_limit = _ad2_limits(
                            airspace, designation)
                        remarks = airspace.remarks
                        if remarks in ('', '-'):
                            remarks = None
                        points = None
                        try:
                            boundary = parse_ad2_boundary(boundary_text)
                            points = [dict(point)
                                      for point in boundary['points']]
                        except BoundaryError as error:
                            result['tmz_rmz_failures'].append({
                                'name': designation,
                                'icao': icao,
                                'reason': f'boundary failed to parse: {error}',
                                'boundary_text': _cleaned_boundary_text(
                                    boundary_text),
                            })
                        result['tmz_rmz'].append({
                            'name': designation,
                            'upper_limit': upper_limit,
                            'lower_limit': lower_limit,
                            '_class': _single_class(
                                str(airspace.class_), designation),
                            'frequency': _fmc_frequency_string(frequency),
                            'remarks': remarks,
                            'boundary': points,
                            'boundary_text': _cleaned_boundary_text(
                                boundary_text),
                            'tmz': zone_target == 'tmz',
                            'rmz': zone_target == 'rmz',
                            'source': f'{icao} {_AD2_SECTION}',
                        })
                    continue

                boundary = parse_ad2_boundary(
                    _ad2_boundary_text(airspace))
                source = f'{icao} {_AD2_SECTION}'
                points = [dict(point) for point in boundary['points']]

                if target == 'atzs':
                    result['atzs'].append({
                        'name': designation,
                        'boundary': points,
                        'source': source,
                    })
                    continue

                upper_limit, lower_limit = _ad2_limits(airspace, designation)
                members.setdefault(designation, []).append(icao)
                result['ctrs'].append({
                    'name': designation,
                    'upper_limit': upper_limit,
                    'lower_limit': lower_limit,
                    '_class': _single_class(
                        str(airspace.class_), designation),
                    'frequency': _fmc_frequency_string(frequency),
                    'frequency_eaip': _fmc_frequency_string(frequency),
                    'frequency_annotation': '',
                    'frequency_ambiguous': False,
                    'squawk': squawk_eaip,
                    'squawk_eaip': squawk_eaip,
                    'squawk_codes': _squawk_codes(squawk_eaip),
                    'boundary': points,
                    'band_index': 0,
                    'frequencies': [],
                    'exclusions': [],
                    'source': source,
                })
            except BoundaryError as error:
                fail(designation, f'boundary failed to parse: {error}', icao)
            except Exception as error:  # noqa: BLE001 - keep the other rows
                fail(designation, str(error), icao)

    result['ctrs'] = _dedupe_ad2(result['ctrs'], 'ctrs')
    result['atzs'] = _dedupe_ad2(result['atzs'], 'atzs')
    result['tmz_rmz'] = _dedupe_ad2(result['tmz_rmz'], 'tmz_rmz')
    seen_failures = set()
    unique_failures = []
    for failure in result['tmz_rmz_failures']:
        key = _normalise_name(failure['name'])
        if key in seen_failures:
            continue
        seen_failures.add(key)
        unique_failures.append(failure)
    result['tmz_rmz_failures'] = unique_failures
    _apply_shared_ctr_fmc(result['ctrs'], members, fmc_pages)
    return result


def merge_ad2_airspaces(
        enr_result: typing.Mapping[str, typing.List[dict]],
        ad2_result: typing.Mapping[str, typing.List[dict]],
) -> typing.Dict[str, typing.List[dict]]:
    """
    Add AD-2 CTR/ATZ results to the ENR-2.1 export without changing ENR rows.

    A CTR whose name matches an ENR-2.1 CTR after normalising case and spacing
    is dropped from the AD-2 additions, the ENR record is kept, and the
    duplicate is recorded in ``skipped`` with reason ``duplicate CTR name``.

    :param enr_result: Result of :func:`export_airspaces`.
    :param ad2_result: Result of :func:`export_ad2_airspaces`.
    :return: A new dict with ``ctas``, ``ctrs``, ``tma``, ``fir_uir``,
        ``atzs``, ``tmz_rmz``, ``skipped``, ``failures`` (AD-2),
        ``tmz_rmz_failures`` and ``enr_failures`` (ENR-2.1 boundary) lists.
        ENR entries are not copied or modified.
    """
    merged = {
        'ctas': list(enr_result.get('ctas') or []),
        'ctrs': list(enr_result.get('ctrs') or []),
        'tma': list(enr_result.get('tma') or []),
        'fir_uir': list(enr_result.get('fir_uir') or []),
        'atzs': list(ad2_result.get('atzs') or []),
        'tmz_rmz': list(ad2_result.get('tmz_rmz') or []),
        'skipped': list(enr_result.get('skipped') or []),
        'failures': list(ad2_result.get('failures') or []),
        'tmz_rmz_failures': list(
            ad2_result.get('tmz_rmz_failures') or []),
        'enr_failures': list(enr_result.get('enr_failures') or []),
    }

    enr_names = {_normalise_name(entry['name']) for entry in merged['ctrs']}
    for entry in ad2_result.get('ctrs') or []:
        name = entry['name']
        if _normalise_name(name) in enr_names:
            source = entry.get('source') or ''
            merged['skipped'].append({
                'name': name,
                'reason': 'duplicate CTR name; ENR-2.1 record kept',
                'icao': source.split()[0] if source.split() else '',
            })
            continue
        merged['ctrs'].append(entry)
        enr_names.add(_normalise_name(name))

    merged['skipped'].extend(ad2_result.get('skipped') or [])
    return merged


def export_airspaces_with_ad2(
        enr_html: str,
        ad2_pages: typing.Mapping[str, str],
) -> typing.Dict[str, typing.List[dict]]:
    """
    Export ENR-2.1 CTA/CTR/TMA plus AD-2 2.17 CTR/ATZ in one result.

    CTA and TMA data are exactly the ENR-2.1 export; only CTRs are extended and
    a new ``atzs`` list is added.

    A record whose boundary fails to parse is skipped and listed in
    ``enr_failures``; the other records and the AD-2 rows are still exported.

    :param enr_html: The eAIP ENR-2.1 HTML document.
    :param ad2_pages: Mapping of AD-2 fixture filename to HTML text.
    :return: The merged result from :func:`merge_ad2_airspaces`.
    """
    records = parse_enr21(enr_html)
    boundaries, failed = parse_boundaries(records)
    enr_result = export_airspaces(records, boundaries, failed)
    ad2_result = export_ad2_airspaces(ad2_pages)
    return merge_ad2_airspaces(enr_result, ad2_result)


def export_airspaces(
        records: typing.Iterable[typing.Mapping[str, typing.Any]],
        boundaries: typing.Mapping[str, typing.Mapping[str, typing.Any]],
        boundary_failures: typing.Optional[
            typing.Iterable[typing.Tuple[str, str]]] = None,
) -> typing.Dict[str, typing.List[dict]]:
    """
    Export ENR-2.1 records in caa-map's CTA, CTR and TMA JSON shapes.

    Each band becomes one entry, so a record with two bands yields two
    entries that share the same boundary; ``band_index`` is 0-based. The
    exception is LONDON and SCOTTISH FIR/UIR: each named airspace is exported
    once to ``fir_uir`` using its first printed band (the London and Scottish
    FIRs print a second, lower band with the same boundary). Other FIR/UIR/OCA
    records (SHANWICK OCEANIC FIR, SHANWICK OCEANIC CONTROL AREA (OCA)) have
    no CTA/CTR/TMA keyword and are listed in ``skipped`` with a reason. Name
    routing raises when a name matches more than one keyword.

    A record named in ``boundary_failures`` (the second element returned by
    :func:`eaip.airspace.boundary.parse_boundaries`) is skipped and reported in
    ``enr_failures`` under ``name``, ``row_id``, ``error`` and
    ``boundary_text`` (whitespace-collapsed). Only boundary parse failures are
    isolated this way; every other invalid record still raises.

    Entry keys are always ``name``, ``upper_limit``, ``lower_limit``,
    ``_class``, ``frequency``, ``frequency_eaip``, ``frequency_on_chart``,
    ``frequency_verified``, ``frequency_annotation``,
    ``frequency_ambiguous``, ``squawk``, ``boundary``, ``band_index``,
    ``frequencies``, ``exclusions`` and ``source``; CTA and TMA entries also
    have boolean ``tmz`` and ``rmz`` flags from
    :func:`eaip.enr21.tmz_rmz_flags`. ``frequency`` is the
    chart value from :func:`chart_frequency` as a MHz float, or ``''`` when
    the chart prints nothing; ``frequency_eaip`` is the E8c pick from
    :func:`select_frequency`; ``frequency_on_chart`` says whether the rule
    prints a value; ``frequency_verified`` is True only for records in
    :data:`CHART_VERIFIED_RECORDS` that James checked by hand;
    ``frequency_annotation`` is the chart frequency's annotation (``''``
    when none); ``frequency_ambiguous`` is True when the record has more than
    one distinct non-secondary frequency; ``frequencies`` is every distinct
    MHz float in document order; ``squawk`` is always ``''`` because ENR-2.1
    has no machine-readable squawk. Boundary points are WGS84 decimal degrees
    and the ring is closed (first point equals last).

    :param records: Records from :func:`eaip.enr21.parse_enr21`.
    :param boundaries: The parsed mapping from
        :func:`eaip.airspace.boundary.parse_boundaries` (first element of its
        return value), keyed by record name.
    :param boundary_failures: Optional ``(name, error message)`` pairs from
        :func:`eaip.airspace.boundary.parse_boundaries` (its second element).
        Records with these names are skipped and reported in ``enr_failures``.
    :return: ``{'ctas': [...], 'ctrs': [...], 'tma': [...],
        'fir_uir': [...], 'skipped': [{'name', 'reason'}],
        'enr_failures': [{'name', 'row_id', 'error', 'boundary_text'}]}`` in
        document order.
    """
    result = {
        'ctas': [], 'ctrs': [], 'tma': [], 'fir_uir': [], 'skipped': [],
        'enr_failures': [],
    }
    failure_messages = dict(boundary_failures or [])

    for record in records:
        name = record['name']
        if name in failure_messages:
            result['enr_failures'].append(
                _enr_failure(record, failure_messages[name]))
            continue

        keyword = _route(name)
        if keyword is None:
            result['skipped'].append(
                {'name': name, 'reason': _SKIPPED_REASON})
            continue

        frequencies = _frequencies(record)
        frequency_text, _, frequency_ambiguous = select_frequency(record)
        frequency_eaip = (_parse_frequency(frequency_text, name)
                          if frequency_text else '')
        chart_value, chart_annotation = chart_frequency(record)
        frequency = '' if chart_value is None else chart_value
        points, exclusions = _boundary(record, boundaries)
        if keyword in ('CTA', 'TMA'):
            tmz, rmz = tmz_rmz_flags(name, record.get('remarks'))
        else:
            tmz = rmz = None

        bands = record['bands']
        if keyword == 'FIR_UIR':
            bands = bands[:1]
        for index, band in enumerate(bands):
            entry = {
                'name': name,
                'upper_limit': _normalise_limit(band.get('upper'), name),
                'lower_limit': _normalise_limit(band.get('lower'), name),
                '_class': _class(band.get('class'), name),
                'frequency': frequency,
                'frequency_eaip': frequency_eaip,
                'frequency_on_chart': chart_value is not None,
                'frequency_verified': name in CHART_VERIFIED_RECORDS,
                'frequency_annotation': chart_annotation,
                'frequency_ambiguous': frequency_ambiguous,
                'squawk': '',
                'boundary': [dict(point) for point in points],
                'band_index': index,
                'frequencies': list(frequencies),
                'exclusions': exclusions,
                'source': _SOURCE,
            }
            if keyword in ('CTA', 'TMA'):
                entry['tmz'] = tmz
                entry['rmz'] = rmz
            result[_TARGETS[keyword]].append(entry)

    return result


def write_airspace_files(
        html: str,
        out_dir: str,
        ad2_pages: typing.Optional[typing.Mapping[str, str]] = None,
) -> typing.Dict[str, list]:
    """
    Parse airspace documents and write the caa-map JSON files.

    With no ``ad2_pages`` this writes exactly the five ENR-2.1 files:
    ``ctas.json``, ``ctrs.json``, ``tma.json``, ``fir_uir.json`` and
    ``skipped_airspaces.json``. With ``ad2_pages`` it also merges AD-2 2.17
    CTR/ATZ rows and writes ``atzs.json``, ``tmz_rmz.json`` and
    ``tmz_rmz_failures.json``; ``ctas.json`` and ``tma.json`` are unchanged
    from the ENR-2.1-only export apart from their CTA/TMA ``tmz``/``rmz``
    flags. Files use UTF-8 and one-space
    indentation. The directory is created if needed. A record whose boundary
    fails to parse is skipped and reported in ``enr_failures`` rather than
    stopping the export; every other invalid record still raises.

    :param html: The eAIP ENR-2.1 HTML document.
    :param out_dir: Directory to write the files into.
    :param ad2_pages: Optional mapping of AD-2 fixture filename to HTML text.
    :return: The same dict as :func:`export_airspaces`, plus ``atzs`` when
        ``ad2_pages`` is given.
    :raises ValueError: If a record is invalid in any way other than a
        boundary parse failure.
    """
    if ad2_pages is None:
        records = parse_enr21(html)
        boundaries, failed = parse_boundaries(records)
        result = export_airspaces(records, boundaries, failed)
        files = _FILES
    else:
        result = export_airspaces_with_ad2(html, ad2_pages)
        files = _FILES + (('atzs', 'atzs.json'),
                          ('tmz_rmz', TMZ_RMZ_FILE),
                          ('tmz_rmz_failures', TMZ_RMZ_FAILURES_FILE))

    os.makedirs(out_dir, exist_ok=True)
    for key, filename in files:
        with open(os.path.join(out_dir, filename), 'w',
                  encoding='utf-8') as handle:
            json.dump(result[key], handle, ensure_ascii=False, indent=1)
    return result


# Positive PIL Image.rotate turns the image counter-clockwise. An easterly
# variation puts magnetic north east of true north, so the rose must turn
# clockwise: rotation = -value. This sign is a chart convention derived from
# the rose image, not something caa-map's code states.
ROSE_ROTATION_SIGN = -1

_DANGER_UPPER_RE = re.compile(r'^(FL\d+|UNL|\d+ FT (?:ALT|AGL))$')
_DANGER_LOWER_RE = re.compile(
    r'^(FL\d+|\d+ FT (?:ALT|AGL)|SFC|As Per AUP / UUP)?$')
# ENR-5.1 note: idents starting "EGRnU" (n = one digit) apply to Unmanned
# Aircraft Systems only. caa-map draws a manned VFR chart, so these records
# are skipped before the UNL/AUP test.
_UAS_ONLY_RE = re.compile(r'^EGR\dU')
# ENR-5.1 remarks markers, in the order caa-map prints them. Each is the
# printed wording: SUACS/SUAAIS tokens, "Pre-flight information" and an
# "SI yyyy/nnnn" statutory-instrument reference. Matching is case-insensitive
# but deliberately does not accept 3-digit-first SI refs, legislation links or
# the unspecific "New SI issued" wording.
_DANGER_MARKERS = (
    ('suacs', re.compile(r'\bSUACS\b', re.IGNORECASE)),
    ('suaais', re.compile(r'\bSUAAIS\b', re.IGNORECASE)),
    ('preflight', re.compile(r'\bPre-flight information\b', re.IGNORECASE)),
    ('si', re.compile(r'\bSI \d{4}/\d+\b', re.IGNORECASE)),
)
_NOTAM_ACTIVATION_RE = re.compile(r'\bactivated\s+by\s+NOTAM\b', re.IGNORECASE)


def _activated_by_notam(activation: typing.Iterable[str]) -> bool:
    """
    Whether ENR-5.1 explicitly prints "activated by NOTAM" among the
    activation texts. Only that printed phrase counts; AUP/UUP, J Series
    NOTAM wording without the phrase, schedules and "See above." do not.
    """
    return any(
        _NOTAM_ACTIVATION_RE.search(re.sub(r'\s+', ' ', text or ''))
        for text in activation)


def _danger_markers(remarks: typing.Optional[str]) -> typing.List[str]:
    """
    Marker names present in an ENR-5.1 record's remarks, in print order.
    """
    if not remarks:
        return []
    return [name for name, pattern in _DANGER_MARKERS
            if pattern.search(remarks)]


def _danger_text(text: typing.Optional[str]) -> str:
    """
    Printed limit text, whitespace-normalised and ``FL 195`` -> ``FL195``.
    """
    if text is None:
        return ''
    value = re.sub(r'\s+', ' ', text).strip()
    match = _FL_RE.match(value)
    if match is not None:
        value = f'FL{match.group(1)}'
    return value


def export_danger(
        records: typing.Iterable[typing.Mapping[str, typing.Any]],
        boundaries: typing.Mapping[str, typing.Mapping[str, typing.Any]],
) -> typing.Dict[str, typing.List[dict]]:
    """
    Export ENR-5.1 records in caa-map's danger.json shape.

    Records whose ident starts ``EGR<n>U`` (``n`` = one digit) are
    unmanned-aircraft-only per the ENR-5.1 note and go to ``skipped`` with
    reason ``uas_only``, checked before the UNL/AUP rule. The remaining
    records are exported when the printed upper limit is ``UNL`` or contains
    a digit. ``As Per AUP / UUP`` upper limits go to ``skipped`` with the
    printed text as the reason. Lower limits may be ``SFC``, ``FL n``,
    ``n FT ALT/AGL``, ``As Per AUP / UUP`` or absent (exported as ``''``).

    Entry keys are always ``name``, ``upper_limit``, ``lower_limit``,
    ``ident``, ``eaip_ident``, ``boundary``, ``section``, ``approximate``,
    ``exclusions``, ``source``, ``markers`` and ``activated_by_notam``.
    ``ident`` is the label form with the leading ``EG`` removed (``EGD044`` ->
    ``D044``) and ``eaip_ident`` is the printed ident. Limits are as printed
    (``FL 195`` -> ``FL195``); boundary points are WGS84 decimal degrees and
    the ring is closed (first equals last). A record missing from
    ``boundaries`` is reported in ``skipped``, not raised. ``markers`` lists
    the remarks markers present, in the fixed order ``suacs``, ``suaais``,
    ``preflight``, ``si``; absent markers are omitted and the list is empty
    when none is printed. ``activated_by_notam`` is True only when an
    activation text explicitly prints "activated by NOTAM" (case-insensitive);
    it is never inferred from schedules, AUP/UUP or other NOTAM wording. Every
    ``skipped`` entry also carries that boolean.

    :param records: Records from :func:`eaip.enr51.parse_enr51`.
    :param boundaries: The parsed mapping from
        :func:`eaip.enr51.parse_enr51_boundaries` (first element of its return
        value), keyed by ident.
    :return: ``{'danger': [...], 'skipped': [{'ident', 'name', 'section',
        'reason'}]}`` in document order.
    :raises ValueError: If an exported limit is not a known printed form, an
        ident does not start with ``EG``, or two exported records share the
        ident after stripping ``EG``.
    """
    result = {'danger': [], 'skipped': []}

    for record in records:
        ident = record['ident']
        name = record['name']
        section = record['section']
        activated_by_notam = _activated_by_notam(
            record.get('activation') or [])
        limits = record.get('limits') or {}
        upper_limit = limits.get('upper')
        upper_text = '' if upper_limit is None else (upper_limit.get('text') or '')

        if isinstance(ident, str) and _UAS_ONLY_RE.match(ident):
            result['skipped'].append({
                'ident': ident,
                'name': name,
                'section': section,
                'reason': 'uas_only',
                'activated_by_notam': activated_by_notam,
            })
            continue

        upper = _danger_text(upper_text)
        if upper != 'UNL' and re.search(r'\d', upper) is None:
            result['skipped'].append({
                'ident': ident,
                'name': name,
                'section': section,
                'reason': upper or 'missing upper limit',
                'activated_by_notam': activated_by_notam,
            })
            continue

        if not isinstance(ident, str) or not ident.startswith('EG'):
            raise ValueError(f'{ident!r}: ident does not start with EG')
        label_ident = ident[2:]

        lower_limit = limits.get('lower')
        lower = _danger_text(
            None if lower_limit is None else lower_limit.get('text'))
        if _DANGER_UPPER_RE.match(upper) is None:
            raise ValueError(f'{ident}: unknown upper limit {upper!r}')
        if _DANGER_LOWER_RE.match(lower) is None:
            raise ValueError(f'{ident}: unknown lower limit {lower!r}')

        parsed = boundaries.get(ident)
        if parsed is None:
            result['skipped'].append({
                'ident': ident,
                'name': name,
                'section': section,
                'reason': 'missing boundary',
                'activated_by_notam': activated_by_notam,
            })
            continue

        result['danger'].append({
            'name': name,
            'upper_limit': upper,
            'lower_limit': lower,
            'ident': label_ident,
            'eaip_ident': ident,
            'boundary': [dict(point) for point in parsed['points']],
            'section': section,
            'approximate': bool(parsed.get('approximate')),
            'exclusions': list(parsed.get('exclusions') or []),
            'source': 'ENR-5.1',
            'markers': _danger_markers(record.get('remarks')),
            'activated_by_notam': activated_by_notam,
        })

    labels = [entry['ident'] for entry in result['danger']]
    duplicates = sorted({label for label in labels if labels.count(label) > 1})
    if duplicates:
        raise ValueError(
            'duplicate danger ident after stripping EG: '
            + ', '.join(duplicates))
    return result


def export_vors(
        records: typing.Iterable[typing.Mapping[str, typing.Any]]
) -> typing.Dict[str, typing.List[dict]]:
    """
    Export ENR-4.1 rows that have a VOR component in caa-map's vors.json shape.

    Only rows whose ``components`` include ``VOR`` are exported (VOR and
    VOR/DME); DME-only and NDB rows go to ``skipped``. ``frequency`` is the
    printed MHz value as a string (``str(value)``), ``dme`` is True when
    ``DME`` is also a component, and ``rotation`` is
    ``ROSE_ROTATION_SIGN * (declination or magnetic_variation)`` in degrees.

    Entry keys are always ``id``, ``location``, ``frequency``, ``dme``,
    ``rotation``, ``name``, ``type``, ``source`` and ``rotation_source``.

    :param records: Records from :func:`eaip.enr41.parse_enr41`.
    :return: ``{'vors': [...], 'skipped': [{'id', 'name', 'type',
        'reason'}]}`` in document order.
    :raises ValueError: If a VOR row has no declination and no magnetic
        variation, or no frequency.
    """
    result = {'vors': [], 'skipped': []}

    for record in records:
        components = record.get('components') or []
        if 'VOR' not in components:
            result['skipped'].append({
                'id': record['id'],
                'name': record['name'],
                'type': record['type'],
                'reason': 'no VOR component',
            })
            continue

        declination = record.get('declination')
        variation = record.get('magnetic_variation')
        if declination is not None:
            start = declination['value']
            rotation_source = 'declination'
        elif variation is not None:
            start = variation['value']
            rotation_source = 'magnetic_variation'
        else:
            raise ValueError(
                f'{record["id"]}: no declination or magnetic variation')

        frequency = record.get('frequency')
        if frequency is None:
            raise ValueError(f'{record["id"]}: missing frequency')
        location = record['location']

        result['vors'].append({
            'id': record['id'],
            'location': {'lat': location['lat'], 'lng': location['lng']},
            'frequency': str(frequency['value']),
            'dme': 'DME' in components,
            'rotation': ROSE_ROTATION_SIGN * start + 0.0,
            'name': record['name'],
            'type': record['type'],
            'source': 'ENR-4.1',
            'rotation_source': rotation_source,
        })

    return result


def write_danger_vors_files(enr51_html: str, enr41_html: str,
                            out_dir: str) -> typing.Dict[str, dict]:
    """
    Parse ENR-5.1 and ENR-4.1 and write the four caa-map JSON files.

    Files are ``danger.json``, ``danger_skipped.json``, ``vors.json`` and
    ``vors_skipped.json``, written with UTF-8 and one-space indentation. The
    directory is created if needed. Boundary failures raise instead of writing
    a partial export.

    :param enr51_html: The eAIP ENR-5.1 HTML document.
    :param enr41_html: The eAIP ENR-4.1 HTML document.
    :param out_dir: Directory to write the four files into.
    :return: ``{'danger': export_danger(...), 'vors': export_vors(...),
        'boundaries': parse_enr51_boundaries(...)[0]}``. The boundaries are
        kept so callers can resolve cross-page same-extent references.
    :raises ValueError: If a boundary fails to parse, or a record is invalid.
    """
    danger_records = parse_enr51(enr51_html)
    boundaries, failed = parse_enr51_boundaries(danger_records)
    if failed:
        raise ValueError(
            f'{len(failed)} boundaries failed to parse: {failed}')

    danger = export_danger(danger_records, boundaries)
    vors = export_vors(parse_enr41(enr41_html))

    os.makedirs(out_dir, exist_ok=True)
    files = (
        ('danger.json', danger['danger']),
        ('danger_skipped.json', danger['skipped']),
        ('vors.json', vors['vors']),
        ('vors_skipped.json', vors['skipped']),
    )
    for filename, value in files:
        with open(os.path.join(out_dir, filename), 'w',
                  encoding='utf-8') as handle:
            json.dump(value, handle, ensure_ascii=False, indent=1)
    return {'danger': danger, 'vors': vors, 'boundaries': boundaries}


def _skipped_navaid(record: typing.Mapping[str, typing.Any],
                    reason: str) -> dict:
    """One ``navaids_skipped.json`` entry."""
    return {
        'id': record['id'],
        'name': record['name'],
        'type': record['type'],
        'reason': reason,
    }


def export_navaids(
        records: typing.Iterable[typing.Mapping[str, typing.Any]],
        source: str = 'ENR-4.1',
) -> typing.Dict[str, typing.List[dict]]:
    """
    Export ENR-4.1 NDB and DME-only rows in caa-map's navaids.json shape.

    VOR and VOR/DME rows belong to vors.json and are ignored here, not
    skipped. An NDB keeps its printed kHz frequency, with ``frequency.value``
    the printed text (for example ``'433.500'``). A DME keeps its printed
    channel and its paired (ghost) frequency in MHz. A row whose required
    value is missing, or whose printed unit differs from the field's unit,
    goes to ``skipped`` with the reason instead of being guessed.

    Entry keys are always ``id``, ``name``, ``type``, ``location``,
    ``frequency``, ``channel``, ``paired_frequency_mhz``, ``elevation_ft``,
    ``hours``, ``remarks`` and ``source``.

    :param records: Records from :func:`eaip.enr41.parse_enr41`.
    :param source: Value for each record's ``source`` field.
    :return: ``{'navaids': [...], 'skipped': [{'id', 'name', 'type',
        'reason'}]}`` in document order. ``location`` is WGS84 decimal
        degrees, ``paired_frequency_mhz`` is MHz and ``elevation_ft`` feet.
    """
    result = {'navaids': [], 'skipped': []}

    for record in records:
        kind = record.get('type')
        if kind not in _NAVAID_TYPES:
            continue

        frequency = None
        channel = None
        paired_frequency_mhz = None
        if kind == 'NDB':
            printed = record.get('frequency')
            if printed is None:
                result['skipped'].append(
                    _skipped_navaid(record, 'missing frequency'))
                continue
            frequency = {'value': printed['text'], 'unit': printed['unit']}
        else:
            dme = record.get('dme') or {}
            channel = dme.get('channel')
            if channel is None:
                result['skipped'].append(
                    _skipped_navaid(record, 'missing channel'))
                continue
            printed = record.get('paired_frequency')
            if printed is not None:
                if printed['unit'] != 'MHz':
                    result['skipped'].append(_skipped_navaid(
                        record,
                        f'paired frequency in {printed["unit"]}, not MHz'))
                    continue
                paired_frequency_mhz = printed['value']

        elevation_ft = None
        elevation = record.get('elevation')
        if elevation is not None:
            if elevation['unit'] != 'FT':
                result['skipped'].append(_skipped_navaid(
                    record, f'elevation in {elevation["unit"]}, not FT'))
                continue
            elevation_ft = elevation['value']

        location = record['location']
        result['navaids'].append({
            'id': record['id'],
            'name': record['name'],
            'type': kind,
            'location': {'lat': location['lat'], 'lng': location['lng']},
            'frequency': frequency,
            'channel': channel,
            'paired_frequency_mhz': paired_frequency_mhz,
            'elevation_ft': elevation_ft,
            'hours': record.get('hours'),
            'remarks': record.get('remarks'),
            'source': source,
        })

    return result


def write_navaids_file(
        enr41_html: str,
        out_dir: str,
        source: str = 'ENR-4.1',
) -> typing.Dict[str, list]:
    """
    Parse ENR-4.1 and write ``navaids.json``.

    ``navaids_skipped.json`` is written only when an NDB or DME row cannot be
    exported; otherwise a stale copy is removed. Files use UTF-8 and
    one-space indentation; the directory is created if needed.

    :param enr41_html: The eAIP ENR-4.1 HTML document.
    :param out_dir: Directory to write the files into.
    :param source: Value for each record's ``source`` field.
    :return: ``{'navaids': [...], 'skipped': [...]}`` as from
        :func:`export_navaids`.
    """
    result = export_navaids(parse_enr41(enr41_html), source=source)
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, NAVAIDS_FILE), 'w',
              encoding='utf-8') as handle:
        json.dump(result['navaids'], handle, ensure_ascii=False, indent=1)
    skipped_path = os.path.join(out_dir, NAVAIDS_SKIPPED_FILE)
    if result['skipped']:
        with open(skipped_path, 'w', encoding='utf-8') as handle:
            json.dump(result['skipped'], handle, ensure_ascii=False, indent=1)
    elif os.path.exists(skipped_path):
        os.remove(skipped_path)
    return result


def _skipped_aerodrome_navaid(
        icao: str,
        ident: str,
        reason: str,
        kind: str = 'NDB',
) -> dict:
    """One ``aerodrome_navaids_skipped.json`` entry."""
    return {
        'id': ident or None,
        'name': ident or None,
        'type': kind,
        'aerodrome': icao,
        'reason': reason,
    }


def export_aerodrome_navaids(
        airfields: typing.Iterable[typing.Any],
        source: str = _AD2_NAVAID_SOURCE,
        enr41_records: typing.Optional[
            typing.Iterable[typing.Mapping[str, typing.Any]]] = None,
) -> typing.Dict[str, typing.List[dict]]:
    """
    Export the AD 2.19 NDB and DME rows on saved AD 2 pages.

    AD 2.19 prints the navaid type in the first cell (``NDB (L)`` with the
    magnetic variation on a second line), then the ident, the frequency or
    channel, the hours, the coordinates, an elevation and the remarks. Only
    rows whose type cell starts with ``NDB`` or is ``DME`` are exported; ILS,
    LOC, ILS/DME, ILS/GP, VOR/DME and VOR rows are ignored, not skipped. AD
    2.19 prints no name, so ``name`` repeats the ident.

    NDB entry keys are always ``id``, ``name``, ``type``, ``aerodrome``,
    ``location``, ``frequency``, ``hours``, ``remarks`` and ``source``.
    ``frequency.value`` is the printed text (``'420.000'``) and its unit is
    ``'kHz'``. DME entry keys are ``id``, ``name``, ``type``, ``aerodrome``,
    ``location``, ``channel``, ``paired_frequency``, ``hours``, ``remarks``
    and ``source``; ``paired_frequency`` is ``{'value', 'unit'}`` in MHz as
    printed (``{'value': '110.900', 'unit': 'MHz'}``) or ``None`` when the
    cell prints only a channel. When ``enr41_records`` contains a record with
    the same ident and coordinates as a DME row, that DME record also has
    ``duplicate_of_enr41: True``; the row is still exported. ``hours`` and
    ``remarks`` are the printed cells, or ``None`` when empty or a dash.
    ``location`` is WGS84 decimal degrees, ``aerodrome`` the AD 2 page's ICAO
    code. NDB records are returned first, in page and printed order, followed
    by DME records in page and printed order.

    :param airfields: Parsed AD 2 airfields (for example from
        :func:`eaip.get_airfield_from_raw_html`).
    :param source: Value for each record's ``source`` field.
    :param enr41_records: Parsed ENR-4.1 records used to flag DME duplicates,
        or ``None`` when duplicate detection is not wanted.
    :return: ``{'navaids': [...], 'skipped': [{'id', 'name', 'type',
        'aerodrome', 'reason'}]}`` in page and printed order.
    """
    result = {'navaids': [], 'skipped': []}
    ndbs = []
    dmes = []

    enr41_locations = {}
    for record in enr41_records or ():
        ident = record.get('id')
        location = record.get('location') or {}
        lat = location.get('lat')
        lng = location.get('lng')
        if ident is None or lat is None or lng is None:
            continue
        enr41_locations.setdefault(str(ident).upper(), []).append(
            (float(lat), float(lng)))

    for airfield in airfields:
        icao = str(airfield.icao).upper()
        for row in _airfield_rows(
                airfield, 'RADIO NAVIGATION AND LANDING AIDS'):
            if not row:
                continue
            type_cell = _cell_text(row[0]).upper()
            if type_cell.startswith('DME'):
                ident = _cell_text(row[1]) if len(row) > 1 else ''
                if not ident:
                    result['skipped'].append(_skipped_aerodrome_navaid(
                        icao, ident, 'missing ident', kind='DME'))
                    continue

                printed = _cell_text(row[2]) if len(row) > 2 else ''
                if not printed:
                    result['skipped'].append(_skipped_aerodrome_navaid(
                        icao, ident, 'missing channel', kind='DME'))
                    continue
                cell = _DME_CHANNEL_RE.match(printed)
                if cell is None:
                    result['skipped'].append(_skipped_aerodrome_navaid(
                        icao, ident,
                        f'unparseable channel/frequency: {printed}',
                        kind='DME'))
                    continue
                if (cell.group('value') is not None
                        and cell.group('unit').upper() != 'MHZ'):
                    result['skipped'].append(_skipped_aerodrome_navaid(
                        icao, ident,
                        'paired frequency in '
                        f'{cell.group("unit")}, not MHz',
                        kind='DME'))
                    continue

                location = _point(row[4] if len(row) > 4 else '')
                if location is None:
                    result['skipped'].append(_skipped_aerodrome_navaid(
                        icao, ident, 'missing location', kind='DME'))
                    continue

                paired_frequency = None
                if cell.group('value') is not None:
                    paired_frequency = {
                        'value': cell.group('value'),
                        'unit': 'MHz',
                    }
                hours = str(row[3]).strip() if len(row) > 3 else ''
                remarks = str(row[6]).strip() if len(row) > 6 else ''
                entry = {
                    'id': ident,
                    'name': ident,
                    'type': 'DME',
                    'aerodrome': icao,
                    'location': location,
                    'channel': cell.group('channel'),
                    'paired_frequency': paired_frequency,
                    'hours': None if hours in ('', '-') else hours,
                    'remarks': None if remarks in ('', '-') else remarks,
                    'source': source,
                }
                if any(
                        abs(location['lat'] - lat) <= 1e-9
                        and abs(location['lng'] - lng) <= 1e-9
                        for lat, lng in enr41_locations.get(
                            ident.upper(), ())):
                    entry['duplicate_of_enr41'] = True
                dmes.append(entry)
                continue
            if not type_cell.startswith('NDB'):
                continue

            ident = _cell_text(row[1]) if len(row) > 1 else ''
            if not ident:
                result['skipped'].append(_skipped_aerodrome_navaid(
                    icao, ident, 'missing ident'))
                continue

            printed = _cell_text(row[2]) if len(row) > 2 else ''
            frequency = _NDB_FREQUENCY_RE.match(printed)
            if frequency is None:
                reason = ('missing frequency' if not printed
                          else f'unparseable frequency: {printed}')
                result['skipped'].append(_skipped_aerodrome_navaid(
                    icao, ident, reason))
                continue
            if frequency.group(2).upper() != 'KHZ':
                result['skipped'].append(_skipped_aerodrome_navaid(
                    icao, ident,
                    f'frequency in {frequency.group(2)}, not kHz'))
                continue

            location = _point(row[4] if len(row) > 4 else '')
            if location is None:
                result['skipped'].append(_skipped_aerodrome_navaid(
                    icao, ident, 'missing location'))
                continue

            hours = str(row[3]).strip() if len(row) > 3 else ''
            remarks = str(row[6]).strip() if len(row) > 6 else ''
            ndbs.append({
                'id': ident,
                'name': ident,
                'type': 'NDB',
                'aerodrome': icao,
                'location': location,
                'frequency': {
                    'value': frequency.group(1),
                    'unit': 'kHz',
                },
                'hours': None if hours in ('', '-') else hours,
                'remarks': None if remarks in ('', '-') else remarks,
                'source': source,
            })

    result['navaids'] = ndbs + dmes
    return result


def write_aerodrome_navaids_file(
        pages: typing.Mapping[str, str],
        out_dir: str,
        source: str = _AD2_NAVAID_SOURCE,
        enr41_html: typing.Optional[str] = None,
) -> typing.Dict[str, list]:
    """
    Parse saved AD 2 pages and write ``aerodrome_navaids.json``.

    A page that cannot be parsed is left out; the AD 2 page failures are
    reported by the AD 2.17 export. When ``enr41_html`` is given, its parsed
    records flag DME rows whose ident and coordinates already appear in
    ENR-4.1. ``aerodrome_navaids_skipped.json`` is written only when an NDB
    or DME row cannot be exported; otherwise a stale copy is removed. Files
    use UTF-8 and one-space indentation; the directory is created if needed.

    :param pages: Saved AD 2 pages keyed by filename.
    :param out_dir: Directory to write the files into.
    :param source: Value for each record's ``source`` field.
    :param enr41_html: Optional ENR-4.1 HTML document for duplicate flags.
    :return: ``{'navaids': [...], 'skipped': [...]}`` as from
        :func:`export_aerodrome_navaids`.
    """
    import eaip

    airfields = []
    for filename in sorted(pages):
        try:
            airfields.append(eaip.get_airfield_from_raw_html(
                pages[filename], _AD2_EAIP_DATE))
        except Exception:  # noqa: BLE001 - the AD 2.17 export reports failures
            continue

    enr41_records = (parse_enr41(enr41_html)
                     if enr41_html is not None else None)
    result = export_aerodrome_navaids(
        airfields, source=source, enr41_records=enr41_records)
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, AERODROME_NAVAIDS_FILE), 'w',
              encoding='utf-8') as handle:
        json.dump(result['navaids'], handle, ensure_ascii=False, indent=1)
    skipped_path = os.path.join(out_dir, AERODROME_NAVAIDS_SKIPPED_FILE)
    if result['skipped']:
        with open(skipped_path, 'w', encoding='utf-8') as handle:
            json.dump(result['skipped'], handle, ensure_ascii=False, indent=1)
    elif os.path.exists(skipped_path):
        os.remove(skipped_path)
    return result


def _aerial_limit(limit: typing.Optional[typing.Mapping[str, typing.Any]]
                  ) -> dict:
    """
    One vertical limit in the aerial_sites.json shape.

    ``value``, ``uom`` and ``code`` stay exactly as tagged; ``text`` is the
    printed limit. A missing paragraph gives nulls and an empty text.
    """
    if limit is None:
        return {'value': None, 'uom': None, 'code': None, 'text': ''}
    return {
        'value': limit.get('value'),
        'uom': limit.get('uom'),
        'code': limit.get('code'),
        'text': limit.get('text') or '',
    }


def export_aerial_sites(
        records: typing.Iterable[typing.Mapping[str, typing.Any]],
        source: str = 'ENR-5.5',
) -> typing.Tuple[typing.List[dict], typing.List[dict]]:
    """
    Export ENR-5.5 records in caa-map's aerial_sites.json shape.

    Every activity type is exported; the renderer decides what to draw. A
    record whose designation matches no known activity type, or whose
    geometry cannot be parsed, is returned as a failure instead of being
    silently dropped. Duplicate names are kept as separate records.

    :param records: Records from :func:`eaip.enr55.parse_enr55`.
    :param source: Value for each record's ``source`` field.
    :return: ``(sites, failures)`` in document order. A site has ``row_id``,
        ``name``, ``activity_type``, ``geometry``, ``upper_limit``,
        ``lower_limit``, ``operator``, ``remarks``, ``activity_times``,
        ``winch``, ``aerotow``, ``winch_max_altitude_ft_agl``,
        ``site_elevation_ft``, ``vfr_id`` and ``source``. Coordinates are
        WGS84 decimal degrees, ``radius_nm`` nautical miles and altitudes
        feet with the printed reference code (``code``). A failure has
        ``row_id``, ``name`` and ``reason``.
    """
    sites = []
    failures = []
    for record in parse_enr55_types(records):
        if record['activity_type'] is None:
            failures.append({
                'row_id': record.get('row_id'),
                'name': record['name'],
                'reason': 'unknown activity type',
            })
            continue

        try:
            geometry = parse_enr55_geometry(record)
        except (BoundaryError, ValueError, KeyError) as error:
            failures.append({
                'row_id': record.get('row_id'),
                'name': record['name'],
                'reason': f'geometry failed to parse: {error}',
            })
            continue

        limits = record.get('limits') or {}
        sites.append({
            'row_id': record.get('row_id'),
            'name': record['name'],
            'activity_type': record['activity_type'],
            'geometry': geometry,
            'upper_limit': _aerial_limit(limits.get('upper')),
            'lower_limit': _aerial_limit(limits.get('lower')),
            'operator': record.get('operator'),
            'remarks': record.get('remarks'),
            'activity_times': list(record.get('activity_times') or []),
            'winch': record['winch'],
            'aerotow': record['aerotow'],
            'winch_max_altitude_ft_agl': record['winch_max_altitude_ft_agl'],
            'site_elevation_ft': record['site_elevation_ft'],
            'vfr_id': record['vfr_id'],
            'source': source,
        })

    return sites, failures


_HELIPORT_GENERIC_NAME_WORDS = frozenset({
    'HOSPITAL', 'HELICOPTER', 'LANDING', 'SITE', 'HELIPAD', 'HELIPORT',
})
HELIPORT_OVERLAP_RADIUS_NM = 0.1


def _heliport_name_tokens(name: str) -> typing.List[str]:
    """Ordered distinctive words in a site name, generic descriptors removed."""
    words = re.sub(r'[^A-Z0-9]+', ' ', (name or '').upper()).split()
    tokens = []
    for word in words:
        if word in _HELIPORT_GENERIC_NAME_WORDS or word in tokens:
            continue
        tokens.append(word)
    return tokens


def _distance_nm(first: typing.Mapping[str, float],
                 second: typing.Mapping[str, float]) -> float:
    """Great-circle distance between two WGS84 points in nautical miles."""
    lat1 = math.radians(first['lat'])
    lat2 = math.radians(second['lat'])
    delta_lat = lat2 - lat1
    delta_lng = math.radians(second['lng'] - first['lng'])
    value = (math.sin(delta_lat / 2.0) ** 2
             + math.cos(lat1) * math.cos(lat2)
             * math.sin(delta_lng / 2.0) ** 2)
    return 3440.065 * 2.0 * math.asin(min(1.0, math.sqrt(value)))


def link_heliport_overlaps(
        aerial_sites: typing.Iterable[typing.Mapping[str, typing.Any]],
        vfr_sites: typing.Iterable[typing.Mapping[str, typing.Any]],
) -> typing.Tuple[typing.List[dict], typing.List[dict],
                  typing.List[dict]]:
    """
    Link ENR-5.5 hospital helipads to the same site in the VFR database.

    Both input collections are copied and never filtered. A link requires
    all of: an ENR-5.5 ``hospital`` point site, a VFR ``HELI`` site within
    :data:`HELIPORT_OVERLAP_RADIUS_NM` (0.1 NM), and compatible names. Names
    are upper-cased, punctuation is ignored, the generic words HOSPITAL,
    HELICOPTER, LANDING, SITE, HELIPAD and HELIPORT are removed, and the
    shorter remaining token list must be a subset of the longer one (so
    ``BRISTOL SOUTHMEAD ...`` matches ``Southmead Hospital``). Matching is
    strict one-to-one: if either side has more than one candidate no link is
    made.

    Each linked pair gets the same ``dedupe_key`` on both copies, in the form
    ``heliport:<SHORT NAME>:<midpoint lat>,<midpoint lng>`` with five decimal
    places. Unmatched records are unchanged (no ``dedupe_key`` field).

    :return: ``(aerial, vfr, matches)`` where ``matches`` lists the paired
        names, locations, distance in NM and shared key for reporting.
    """
    linked_aerial = [dict(record) for record in aerial_sites]
    linked_vfr = [dict(record) for record in vfr_sites]
    aerial_candidates = []
    for index, record in enumerate(linked_aerial):
        if record.get('activity_type') != 'hospital':
            continue
        geometry = record.get('geometry') or {}
        if geometry.get('shape') != 'point':
            continue
        location = geometry.get('location') or {}
        if 'lat' not in location or 'lng' not in location:
            continue
        tokens = _heliport_name_tokens(record.get('name') or '')
        if tokens:
            aerial_candidates.append(
                (index, record, location, tokens))
    vfr_candidates = []
    for index, record in enumerate(linked_vfr):
        if record.get('type') != 'HELI':
            continue
        location = record.get('location') or {}
        if 'lat' not in location or 'lng' not in location:
            continue
        tokens = _heliport_name_tokens(record.get('name') or '')
        if tokens:
            vfr_candidates.append(
                (index, record, location, tokens))

    candidates = []
    aerial_options = {}
    vfr_options = {}
    for aerial_index, aerial, aerial_location, aerial_tokens in aerial_candidates:
        for vfr_index, vfr, vfr_location, vfr_tokens in vfr_candidates:
            if not (set(aerial_tokens) <= set(vfr_tokens)
                    or set(vfr_tokens) <= set(aerial_tokens)):
                continue
            distance = _distance_nm(aerial_location, vfr_location)
            if distance > HELIPORT_OVERLAP_RADIUS_NM:
                continue
            key = (aerial_index, vfr_index)
            candidates.append((key, distance, aerial_location,
                               vfr_location, aerial_tokens, vfr_tokens))
            aerial_options.setdefault(aerial_index, []).append(vfr_index)
            vfr_options.setdefault(vfr_index, []).append(aerial_index)

    matches = []
    for key, distance, aerial_location, vfr_location, aerial_tokens,             vfr_tokens in candidates:
        aerial_index, vfr_index = key
        if (len(aerial_options[aerial_index]) != 1
                or len(vfr_options[vfr_index]) != 1):
            continue
        aerial = linked_aerial[aerial_index]
        vfr = linked_vfr[vfr_index]
        short_tokens = (aerial_tokens
                        if len(aerial_tokens) <= len(vfr_tokens)
                        else vfr_tokens)
        midpoint_lat = (aerial_location['lat'] + vfr_location['lat']) / 2.0
        midpoint_lng = (aerial_location['lng'] + vfr_location['lng']) / 2.0
        dedupe_key = (f"heliport:{' '.join(short_tokens)}:"
                      f'{midpoint_lat:.5f},{midpoint_lng:.5f}')
        aerial['dedupe_key'] = dedupe_key
        vfr['dedupe_key'] = dedupe_key
        matches.append({
            'dedupe_key': dedupe_key,
            'distance_nm': round(distance, 6),
            'aerial_site': {
                'name': aerial.get('name'),
                'row_id': aerial.get('row_id'),
                'location': dict(aerial_location),
                'vfr_id': aerial.get('vfr_id'),
            },
            'vfr_site': {
                'name': vfr.get('name'),
                'ident': vfr.get('ident'),
                'location': dict(vfr_location),
            },
        })
    return linked_aerial, linked_vfr, matches


def write_aerial_sites_file(
        html: str,
        out_dir: str,
        source: str = 'ENR-5.5',
) -> typing.Dict[str, list]:
    """
    Parse ENR-5.5 and write ``aerial_sites.json`` plus its failures sidecar.

    Files use UTF-8 and one-space indentation; the directory is created if
    needed. Row and geometry failures are written, not raised.

    :param html: The eAIP ENR-5.5 HTML document.
    :param out_dir: Directory to write the files into.
    :param source: Value for each record's ``source`` field.
    :return: ``{'aerial_sites': [...], 'failures': [...]}`` as from
        :func:`export_aerial_sites`, with parse failures included in
        ``failures``.
    """
    records, parse_failures = parse_enr55(html)
    sites, export_failures = export_aerial_sites(records, source=source)
    failures = parse_failures + export_failures
    os.makedirs(out_dir, exist_ok=True)
    for filename, value in ((AERIAL_SITES_FILE, sites),
                            (AERIAL_SITES_FAILURES_FILE, failures)):
        with open(os.path.join(out_dir, filename), 'w',
                  encoding='utf-8') as handle:
            json.dump(value, handle, ensure_ascii=False, indent=1)
    return {'aerial_sites': sites, 'failures': failures}


def export_bird_areas(
        records: typing.Iterable[typing.Mapping[str, typing.Any]],
        source: str = 'ENR-5.6',
) -> typing.Tuple[typing.List[dict], typing.List[dict]]:
    """
    Export ENR-5.6 records in the aerial_sites.json limit/geometry shape.

    The printed remarks are kept verbatim (whitespace-normalised). A record
    whose geometry cannot be parsed is returned as a failure instead of being
    silently dropped or guessed.

    :param records: Records from :func:`eaip.enr56.parse_enr56`.
    :param source: Value for each record's ``source`` field.
    :return: ``(areas, failures)`` in document order. An area has ``name``,
        ``category`` (``bird_sanctuary``), ``geometry``, ``upper_limit``,
        ``lower_limit``, ``remarks`` and ``source``. Circle and limit shapes
        match ``aerial_sites.json``; a polygon has ``shape`` and closed
        ``points``. Coordinates are WGS84 decimal degrees, ``radius_nm``
        nautical miles and altitudes feet with the printed reference code.
        A failure has ``row``, ``row_id``, ``name`` and ``reason``.
    """
    areas = []
    failures = []
    for record in records:
        try:
            geometry = parse_enr56_geometry(record)
        except (BoundaryError, ValueError, KeyError) as error:
            failures.append({
                'row': record.get('row'),
                'row_id': record.get('row_id'),
                'name': record['name'],
                'reason': f'geometry failed to parse: {error}',
            })
            continue

        limits = record.get('limits') or {}
        areas.append({
            'name': record['name'],
            'category': 'bird_sanctuary',
            'geometry': geometry,
            'upper_limit': _aerial_limit(limits.get('upper')),
            'lower_limit': _aerial_limit(limits.get('lower')),
            'remarks': record.get('remarks'),
            'source': source,
        })

    return areas, failures


def write_bird_areas_file(
        html: str,
        out_dir: str,
        source: str = 'ENR-5.6',
) -> typing.Dict[str, list]:
    """
    Parse ENR-5.6 and write ``bird_areas.json`` plus its failures sidecar.

    Files use UTF-8 and one-space indentation; the directory is created if
    needed. Row and geometry failures are written, not raised.

    :param html: The eAIP ENR-5.6 HTML document.
    :param out_dir: Directory to write the files into.
    :param source: Value for each record's ``source`` field.
    :return: ``{'bird_areas': [...], 'failures': [...]}`` as from
        :func:`export_bird_areas`, with parse failures included in
        ``failures``.
    """
    records, parse_failures = parse_enr56(html)
    areas, export_failures = export_bird_areas(records, source=source)
    failures = parse_failures + export_failures
    os.makedirs(out_dir, exist_ok=True)
    for filename, value in ((BIRD_AREAS_FILE, areas),
                            (BIRD_AREAS_FAILURES_FILE, failures)):
        with open(os.path.join(out_dir, filename), 'w',
                  encoding='utf-8') as handle:
            json.dump(value, handle, ensure_ascii=False, indent=1)
    return {'bird_areas': areas, 'failures': failures}


_SAME_EXTENT_RE = re.compile(
    r'^Same extent as (?P<target>.+?)\.?$', re.IGNORECASE)


def _same_extent_target(record: typing.Mapping[str, typing.Any]
                        ) -> typing.Optional[str]:
    """The target name in a ``Same extent as <target>`` record, or None."""
    text = re.sub(r'\s+', ' ', record.get('boundary_text') or '').strip()
    if text.endswith('.'):
        text = text[:-1].rstrip()
    match = _SAME_EXTENT_RE.match(text)
    return match.group('target').strip() if match else None


def export_enr53_hazards(
        records: typing.Iterable[typing.Mapping[str, typing.Any]],
        source: str = 'ENR-5.3',
        references: typing.Optional[typing.Mapping[str, dict]] = None,
) -> typing.Tuple[typing.List[dict], typing.List[dict]]:
    """
    Export the ENR-5.3 categories the chart legend shows.

    Only ``CHARTED_CATEGORIES`` (HIRTA, gas venting stations and permanent
    laser sites) are exported. Every other ENR-5.3 category is deliberately
    omitted, including its geometry failures. A charted record whose geometry
    cannot be parsed is returned as a failure instead of being silently
    dropped or guessed.

    ``Same extent as <target>`` records copy the target's geometry.
    References are resolved after every direct parse, so chains work whatever
    their order; a missing target, a target that failed to parse or a cycle
    stays a failure. ``references`` supplies geometry for targets outside this
    page (the ENR-5.3 export passes the parsed ENR-5.1 areas keyed by both
    ident and name). Local records take precedence over supplied references.

    :param records: Records from :func:`eaip.enr53.parse_enr53`.
    :param source: Value for each record's ``source`` field.
    :param references: Geometry by target ident/name for records on another
        page, already in the shape described below.
    :return: ``(hazards, failures)`` in document order. A hazard has ``name``,
        ``category``, ``geometry``, ``upper_limit``, ``lower_limit``,
        ``remarks`` and ``source``. Circle and limit shapes match
        ``aerial_sites.json``; a polygon has ``shape`` and closed ``points``.
        Coordinates are WGS84 decimal degrees, ``radius_nm`` nautical miles
        and altitudes feet with the printed reference code. A failure has
        ``row``, ``row_id``, ``name`` and ``reason``.
    """
    records = list(records)
    references = dict(references or {})
    charted = tuple(CHARTED_CATEGORIES)

    geometries = {}
    errors = {}
    wanted = {}
    for record in records:
        target = _same_extent_target(record)
        if target is not None:
            wanted[record['name']] = target
            continue
        try:
            geometries[record['name']] = parse_enr53_geometry(record)
        except (BoundaryError, ValueError, KeyError) as error:
            errors[record['name']] = str(error)

    for name, geometry in references.items():
        geometries.setdefault(name, geometry)

    while wanted:
        progressed = False
        for name, target in list(wanted.items()):
            if target in geometries:
                geometries[name] = geometries[target]
                del wanted[name]
                progressed = True
            elif target in errors:
                errors[name] = (
                    f'Same extent as {target!r}: target record failed to parse '
                    f'({errors[target]})')
                del wanted[name]
                progressed = True
        if not progressed:
            for name, target in wanted.items():
                if target in wanted:
                    errors[name] = (
                        f'Same extent as {target!r}: circular same-extent '
                        f'reference')
                else:
                    errors[name] = (
                        f'Same extent as {target!r}: no record with that name')
            break

    hazards = []
    failures = []
    for record in records:
        if record.get('category') not in charted:
            continue
        name = record['name']
        if name in errors:
            failures.append({
                'row': record.get('row'),
                'row_id': record.get('row_id'),
                'name': name,
                'reason': f'geometry failed to parse: {errors[name]}',
            })
            continue

        limits = record.get('limits') or {}
        hazards.append({
            'name': name,
            'category': record['category'],
            'geometry': geometries[name],
            'upper_limit': _aerial_limit(limits.get('upper')),
            'lower_limit': _aerial_limit(limits.get('lower')),
            'remarks': record.get('remarks'),
            'source': source,
        })

    return hazards, failures


def write_enr53_hazards_file(
        html: str,
        out_dir: str,
        source: str = 'ENR-5.3',
        references: typing.Optional[typing.Mapping[str, dict]] = None,
) -> typing.Dict[str, list]:
    """
    Parse ENR-5.3 and write ``enr53_hazards.json`` plus its failures sidecar.

    Files use UTF-8 and one-space indentation; the directory is created if
    needed. Row and geometry failures are written, not raised.

    :param html: The eAIP ENR-5.3 HTML document.
    :param out_dir: Directory to write the files into.
    :param source: Value for each record's ``source`` field.
    :param references: Geometry by ident/name for same-extent targets on
        another page, as for :func:`export_enr53_hazards`.
    :return: ``{'enr53_hazards': [...], 'failures': [...]}`` as from
        :func:`export_enr53_hazards`, with parse failures included in
        ``failures``.
    """
    records, parse_failures = parse_enr53(html)
    hazards, export_failures = export_enr53_hazards(
        records, source=source, references=references)
    failures = parse_failures + export_failures
    os.makedirs(out_dir, exist_ok=True)
    for filename, value in ((ENR53_HAZARDS_FILE, hazards),
                            (ENR53_HAZARDS_FAILURES_FILE, failures)):
        with open(os.path.join(out_dir, filename), 'w',
                  encoding='utf-8') as handle:
            json.dump(value, handle, ensure_ascii=False, indent=1)
    return {'enr53_hazards': hazards, 'failures': failures}


_ENR52_UPPER_RE = re.compile(r'^(?:FL\d+|UNL|\d+ FT (?:ALT|AGL))$')
_ENR52_LOWER_RE = re.compile(
    r'^(?:FL\d+|UNL|\d+ FT (?:ALT|AGL)|SFC)$')


def _enr52_limit(limit: typing.Optional[typing.Mapping[str, typing.Any]],
                 name: str, key: str) -> str:
    """
    One printed vertical limit, normalised as in ``danger.json``.

    An absent or unrecognised limit raises instead of being guessed.
    """
    text = _danger_text(
        None if limit is None else limit.get('text'))
    pattern = _ENR52_UPPER_RE if key == 'upper' else _ENR52_LOWER_RE
    if pattern.match(text) is None:
        raise ValueError(f'{name}: unsupported {key} limit {text!r}')
    return text


def export_aiaa_ata(
        records: typing.Iterable[typing.Mapping[str, typing.Any]],
        source: str = 'ENR-5.2',
) -> typing.Tuple[typing.List[dict], typing.List[dict]]:
    """
    Export only the charted ENR-5.2 AIAA and ATA records.

    The page's remaining categories (MTA, TRA, TRAG, AARA/ARA, NSGA, ASAC and
    the navigational flying training approach area) are deliberately omitted;
    their geometry is not parsed or reported. A charted record whose geometry
    or vertical limits cannot be read becomes a failure instead of being
    guessed.

    :param records: Records from :func:`eaip.enr52.parse_enr52`.
    :param source: Value for each record's ``source`` field.
    :return: ``(areas, failures)`` in document order. An area has ``name``,
        ``category`` (``'aiaa'`` or ``'ata'``), ``upper_limit``,
        ``lower_limit``, ``frequency`` (list of printed MHz strings), and
        ``boundary`` (closed WGS84 point list). ``approximate`` flags a
        coastline chord, ``exclusions`` keeps printed exclusion text without
        subtracting geometry, ``remarks`` is the printed remarks text or
        None, and ``source`` is the supplied label. A failure has ``row``,
        ``row_id``, ``name`` and ``reason``.
    """
    areas = []
    failures = []
    for record in records:
        if record.get('category') not in ENR52_CHARTED_CATEGORIES:
            continue

        name = record['name']
        try:
            geometry = parse_enr52_geometry(record)
        except (BoundaryError, ValueError, KeyError) as error:
            failures.append({
                'row': record.get('row'),
                'row_id': record.get('row_id'),
                'name': name,
                'reason': f'geometry failed to parse: {error}',
            })
            continue

        limits = record.get('limits') or {}
        try:
            upper_limit = _enr52_limit(
                limits.get('upper'), name, 'upper')
            lower_limit = _enr52_limit(
                limits.get('lower'), name, 'lower')
        except ValueError as error:
            failures.append({
                'row': record.get('row'),
                'row_id': record.get('row_id'),
                'name': name,
                'reason': str(error),
            })
            continue

        areas.append({
            'name': name,
            'category': record['category'],
            'upper_limit': upper_limit,
            'lower_limit': lower_limit,
            'frequency': list(record.get('frequency') or []),
            'boundary': [dict(point) for point in geometry['points']],
            'approximate': bool(geometry.get('approximate')),
            'exclusions': list(geometry.get('exclusions') or []),
            'remarks': record.get('remarks'),
            'source': source,
        })

    return areas, failures


def write_aiaa_ata_file(
        html: str,
        out_dir: str,
        source: str = 'ENR-5.2',
) -> typing.Dict[str, list]:
    """
    Parse ENR-5.2 and write ``aiaa_ata.json`` plus its failures sidecar.

    Files use UTF-8 and one-space indentation; the directory is created if
    needed. Row, geometry and limit failures are written, not raised.

    :param html: The eAIP ENR-5.2 HTML document.
    :param out_dir: Directory to write the files into.
    :param source: Value for each record's ``source`` field.
    :return: ``{'aiaa_ata': [...], 'failures': [...]}`` as from
        :func:`export_aiaa_ata`, with parse failures included in
        ``failures``.
    """
    records, parse_failures = parse_enr52(html)
    areas, export_failures = export_aiaa_ata(records, source=source)
    failures = parse_failures + export_failures
    os.makedirs(out_dir, exist_ok=True)
    for filename, value in ((AIAA_ATA_FILE, areas),
                            (AIAA_ATA_FAILURES_FILE, failures)):
        with open(os.path.join(out_dir, filename), 'w',
                  encoding='utf-8') as handle:
            json.dump(value, handle, ensure_ascii=False, indent=1)
    return {'aiaa_ata': areas, 'failures': failures}


def _lars_section(soup: BeautifulSoup):
    """
    The ENR 1.6 paragraph 4.1.6 ``div``, found by its printed number.

    The paragraph id (``ENR-1.6.4.1.6``) is used as a fallback. A page with
    two matching paragraphs is ambiguous and raises.
    """
    matches = []
    for div in soup.find_all('div'):
        number = div.find('span', class_='Numbering', recursive=False)
        if number is None:
            continue
        if ' '.join(number.get_text(' ', strip=True).split()) == _LARS_NUMBER:
            matches.append(div)

    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise ValueError(
            f'ENR 1.6 paragraph {_LARS_NUMBER} is ambiguous: '
            f'{len(matches)} matches')

    by_id = soup.find(id='ENR-1.6.4.1.6')
    if by_id is not None:
        return by_id
    raise ValueError(f'ENR 1.6 paragraph {_LARS_NUMBER} not found')


def _lars_lines(cell) -> typing.List[str]:
    """
    Printed lines of one table cell, in page order.

    Each paragraph and each ``<br>``-separated line is one value. Empty
    cells give an empty list.
    """
    paragraphs = cell.find_all('p')
    elements = paragraphs or [cell]
    values = []
    for element in elements:
        for line in _text_with_breaks(element).split('\n'):
            line = ' '.join(line.split())
            if line:
                values.append(line)
    return values


def parse_lars(html: str) -> typing.Tuple[
        typing.List[dict], typing.List[dict]]:
    """
    Parse ENR 1.6 paragraph 4.1.6 (LARS) into one entry per source row.

    The table columns are Unit, Position, Frequency (MHz)/Channel, Service
    Radius (NM) and Availability/Remarks. Every value is kept as printed
    text, with no ICAO matching, airfield filtering or frequency choice.
    Multiple values in one cell stay a list in page order; blank cells give
    an empty list. The Availability/Remarks cell is exported under ``hours``
    so any remarks printed there are kept with the row. Units are MHz or the
    printed channel (frequency), nautical miles (radius) and the printed
    position format; nothing is converted.

    A row with the wrong cell count, a missing unit or a multi-line unit is
    not exported: it is returned as a failure with ``row`` (1-based table row,
    header included), ``name`` and ``reason``. No row is silently skipped.

    :param html: The eAIP ENR 1.6 HTML document.
    :return: ``(entries, failures)``. Each entry has ``unit``, ``position``,
        ``frequency``, ``radius``, ``hours`` and ``source`` keys, in document
        order.
    :raises ValueError: If paragraph 4.1.6, its table or the expected header
        is missing or ambiguous.
    """
    soup = remove_noncurrent_amendments(BeautifulSoup(html, 'html.parser'))
    section = _lars_section(soup)

    tables = section.find_all('table')
    if len(tables) != 1:
        raise ValueError(
            f'ENR 1.6 paragraph {_LARS_NUMBER}: expected one table, '
            f'found {len(tables)}')
    table = tables[0]
    rows = table.find_all('tr')
    if not rows:
        raise ValueError(
            f'ENR 1.6 paragraph {_LARS_NUMBER}: table has no rows')

    header = rows[0].find_all(['th', 'td'], recursive=False)
    labels = [' '.join(_lars_lines(cell)) for cell in header]
    if len(labels) != len(_LARS_HEADERS):
        raise ValueError(
            f'ENR 1.6 paragraph {_LARS_NUMBER} header: expected '
            f'{len(_LARS_HEADERS)} columns, found {len(labels)}')
    for label, expected in zip(labels, _LARS_HEADERS):
        if not label.startswith(expected):
            raise ValueError(
                f'ENR 1.6 paragraph {_LARS_NUMBER} header: expected '
                f'{expected!r}, found {label!r}')

    entries = []
    failures = []
    for row_number, row in enumerate(rows[1:], start=2):
        cells = row.find_all(['td', 'th'], recursive=False)
        name = ' '.join(_lars_lines(cells[0])) if cells else ''
        if len(cells) != len(_LARS_HEADERS):
            failures.append({
                'row': row_number,
                'name': name,
                'reason': (f'expected {len(_LARS_HEADERS)} columns, '
                           f'found {len(cells)}'),
            })
            continue

        units = _lars_lines(cells[0])
        if not units:
            failures.append({
                'row': row_number,
                'name': '',
                'reason': 'missing unit',
            })
            continue
        if len(units) != 1:
            failures.append({
                'row': row_number,
                'name': ' '.join(units),
                'reason': f'unit has {len(units)} lines',
            })
            continue

        entries.append({
            'unit': units[0],
            'position': _lars_lines(cells[1]),
            'frequency': _lars_lines(cells[2]),
            'radius': _lars_lines(cells[3]),
            'hours': _lars_lines(cells[4]),
            'source': 'ENR-1.6',
        })

    return entries, failures


def write_lars_file(html: str, out_dir: str) -> typing.Dict[str, list]:
    """
    Parse ENR 1.6 paragraph 4.1.6 and write ``lars.json`` and
    ``lars_failures.json``.

    Files use UTF-8 and one-space indentation; the directory is created if
    needed. Row failures are written, not raised.

    :param html: The eAIP ENR 1.6 HTML document.
    :param out_dir: Directory to write the files into.
    :return: ``{'lars': [...], 'failures': [...]}`` as from
        :func:`parse_lars`.
    :raises ValueError: If the paragraph, table or header is missing or
        ambiguous.
    """
    entries, failures = parse_lars(html)
    os.makedirs(out_dir, exist_ok=True)
    for filename, value in ((LARS_FILE, entries),
                            (LARS_FAILURES_FILE, failures)):
        with open(os.path.join(out_dir, filename), 'w',
                  encoding='utf-8') as handle:
            json.dump(value, handle, ensure_ascii=False, indent=1)
    return {'lars': entries, 'failures': failures}


def export_matz(html: str,
                airfields: typing.Iterable[dict] = (),
                vfr_sites: typing.Iterable[dict] = ()) -> typing.Tuple[
                    typing.List[dict], typing.List[dict]]:
    """
    Parse ENR 2.2 paragraph 2.4 and attach ICAO codes by exact name.

    ``icao`` comes only from an exact case- and spacing-insensitive match
    against the exported airfields (``id``) or VFR sites (``icao``). There is
    no fuzzy matching; an unmatched or conflicting name keeps ``None``.

    :return: ``(records, failures)`` as from :func:`eaip.enr22.parse_enr22`.
    """
    records, failures = parse_enr22(html)
    for record in records:
        record['icao'] = match_icao(record['name'], airfields, vfr_sites)
    return records, failures


def write_matz_file(html: str, out_dir: str,
                    airfields: typing.Iterable[dict] = (),
                    vfr_sites: typing.Iterable[dict] = ()) -> typing.Dict[str, list]:
    """
    Parse ENR 2.2 paragraph 2.4 and write ``matz_raw.json`` and
    ``matz_failures.json``.

    Files use UTF-8 and one-space indentation; the directory is created if
    needed. Row failures are written, not raised. Limits stay as printed
    (no AGL conversion) and stubs with a dash or ``See Remark`` are ``null``.

    :param html: The eAIP ENR 2.2 HTML document.
    :param out_dir: Directory to write the files into.
    :param airfields: Exported airfield records used for exact-name ICAO
        matching.
    :param vfr_sites: Exported VFR site records used for exact-name ICAO
        matching.
    :return: ``{'matz': [...], 'failures': [...]}``.
    :raises ValueError: If the paragraph, table or header is missing or
        ambiguous.
    """
    records, failures = export_matz(html, airfields, vfr_sites)
    os.makedirs(out_dir, exist_ok=True)
    for filename, value in ((MATZ_FILE, records),
                            (MATZ_FAILURES_FILE, failures)):
        with open(os.path.join(out_dir, filename), 'w',
                  encoding='utf-8') as handle:
            json.dump(value, handle, ensure_ascii=False, indent=1)
    return {'matz': records, 'failures': failures}


def export_military_atzs(
        html: str, civil_atz_names: typing.Iterable[str] = ()
) -> typing.Tuple[typing.List[dict], typing.List[dict]]:
    """
    Parse the ENR 2.2 military ATZ table without mixing it into AD 2.17.

    The returned records carry ``source`` ``'ENR 2.2 military ATZ'`` so that
    caa-map can choose whether to draw them. A name that exactly matches an
    already exported civil ATZ is reported in the failure list.

    :param html: The eAIP ENR 2.2 HTML document.
    :param civil_atz_names: Names already exported from AD 2.17.
    :return: ``(records, failures)`` as from
        :func:`eaip.enr22.parse_military_atzs`.
    """
    return parse_military_atzs(html, civil_atz_names)


def write_military_atzs_file(
        html: str, out_dir: str,
        civil_atz_names: typing.Iterable[str] = ()
) -> typing.Dict[str, list]:
    """
    Parse the ENR 2.2 military ATZ table and write two separate files.

    ``military_atzs.json`` holds the records and
    ``military_atzs_failures.json`` the row failures. Files use UTF-8 and
    one-space indentation; the directory is created if needed. Row failures
    are written, not raised. Nothing is added to ``atzs.json``.

    :param html: The eAIP ENR 2.2 HTML document.
    :param out_dir: Directory to write the files into.
    :param civil_atz_names: Names already exported from AD 2.17, used only to
        report exact name collisions.
    :return: ``{'military_atzs': [...], 'failures': [...]}``.
    :raises ValueError: If the table or its header is missing or ambiguous.
    """
    records, failures = export_military_atzs(html, civil_atz_names)
    os.makedirs(out_dir, exist_ok=True)
    for filename, value in ((MILITARY_ATZ_FILE, records),
                            (MILITARY_ATZ_FAILURES_FILE, failures)):
        with open(os.path.join(out_dir, filename), 'w',
                  encoding='utf-8') as handle:
            json.dump(value, handle, ensure_ascii=False, indent=1)
    return {'military_atzs': records, 'failures': failures}

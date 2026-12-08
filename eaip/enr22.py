"""Parse ENR 2.2 MATZ and military ATZ tables.

Paragraph 2.4 prints one table: designation and mid-point of the longest
runway, AD elevation, core radius/limits, two stubs, controlling unit and
frequency, hours and remarks. Values are kept as printed; no geometry is
invented and the stub headings are the printed ``°T to AD`` values.

The military ATZ table prints one row per zone: name and lateral limits
(a circle, or a combination of arcs), vertical limits, class, unit, callsign,
channel/frequency, hours and remarks. A circle becomes a WGS84
decimal-degree centre and its published radius in nautical miles; a
non-circular lateral limit keeps ``centre`` null and the printed text in
``lateral_limits``. The service columns keep their printed strings; every
frequency in the cell is kept, in order, as MHz text.
"""

import re
import typing

from bs4 import BeautifulSoup

from eaip.amendments import remove_noncurrent_amendments
from eaip.enr21 import _text_with_breaks
from eaip.enr41 import _parse_coordinate


_SECTION_ID = 'ENR-2.2.2.4'
_SECTION_NUMBER = '2.4'
_SECTION_TITLE = 'MATZ Participating Aerodromes'
_HEADERS = (
    'MATZ Designation',
    'AD Elevation',
    'MATZ Core Radius/Limits',
    '1st Stub',
    '2nd Stub',
    'Controlling',
    'Hours of applicability',
    'Remarks',
)
_MISSING = frozenset(('', '-', '–', '—'))
_SEE_REMARK = 'see remark'
_COORD_RE = re.compile(
    r'(?P<lat>\d{6}(?:\.\d+)?[NS])\s+'
    r'(?P<lng>\d{7}(?:\.\d+)?[EW])')
_CORE_RE = re.compile(
    r'Radius:\s*(?P<radius>\d+(?:\.\d+)?)\s*NM\s*'
    r'Upper\s+Limit:\s*(?P<upper>.*?)\s*'
    r'Lower\s+Limit:\s*(?P<lower>.*)',
    re.IGNORECASE | re.DOTALL)
_STUB_RE = re.compile(
    r'^(?P<heading>\d{2,3})\s*(?P<distance>\d+(?:\.\d+)?)\s*NM\s*'
    r'Upper\s+Limit:\s*(?P<upper>.*?)\s*'
    r'Lower\s+Limit:\s*(?P<lower>.*)$',
    re.IGNORECASE | re.DOTALL)
_SEE_REMARK_RE = re.compile(r'\s*See\s+Remark\s*$', re.IGNORECASE)
_FREQUENCY_RE = re.compile(r'\b\d{3}\.\d{3}\b')
_NON_STANDARD_RE = re.compile(r'non-standard', re.IGNORECASE)

MILITARY_ATZ_SOURCE = 'ENR 2.2 military ATZ'
_MILITARY_COLUMNS = 5
_MILITARY_HEADERS = (
    ('Name',),
    ('Unit Providing',),
    ('Callsign',),
    ('Channel/Frequency',),
    ('Remarks',),
)
_MILITARY_CIRCLE_RE = re.compile(
    r'A circle,\s*(?P<radius>\d+(?:\.\d+)?)\s*NM\s*radius,\s*'
    r'centred at\s+(?P<lat>\d{6}(?:\.\d+)?[NS])\s+'
    r'(?P<lng>\d{7}(?:\.\d+)?[EW])',
    re.IGNORECASE)
_MILITARY_ARC_RE = re.compile(
    r'arc of a circle radius\s*(?P<radius>\d+(?:\.\d+)?)\s*NM',
    re.IGNORECASE)
_MILITARY_UPPER_RE = re.compile(
    r'Upper limit:\s*(?P<value>.*?)\s*Lower limit:',
    re.IGNORECASE | re.DOTALL)
_MILITARY_LOWER_RE = re.compile(
    r'Lower limit:\s*(?P<value>.*?)\s*(?:Minimum limit:|Class:|$)',
    re.IGNORECASE | re.DOTALL)
_MILITARY_CLASS_RE = re.compile(r'Class:\s*(?P<value>[A-Za-z])', re.IGNORECASE)
_MILITARY_LANGUAGE_RE = re.compile(
    r'^(?:English|French|German|Spanish)$', re.IGNORECASE)


def _normalise(text: str) -> str:
    """Collapse whitespace runs and strip the ends."""
    return ' '.join(str(text or '').split())


def _number(text: str) -> typing.Union[int, float]:
    """A printed number as an int when integral, else a float."""
    value = float(text)
    return int(value) if value.is_integer() else value


def _strip_see_remark(text: str) -> str:
    """Remove a trailing ``See Remark`` reference from a limit value."""
    return _SEE_REMARK_RE.sub('', text).strip()


def _matz_section(soup: BeautifulSoup):
    """The ENR-2.2 paragraph 2.4 ``div``."""
    section = soup.find(id=_SECTION_ID)
    if section is not None:
        return section

    matches = []
    for div in soup.find_all('div'):
        number = div.find('span', class_='Numbering', recursive=False)
        if number is None:
            continue
        if _normalise(number.get_text(' ', strip=True)) != _SECTION_NUMBER:
            continue
        if (_SECTION_TITLE.lower()
                in _normalise(div.get_text(' ', strip=True)).lower()):
            matches.append(div)

    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise ValueError(
            f'ENR 2.2 paragraph {_SECTION_NUMBER} is ambiguous: '
            f'{len(matches)} matches')
    raise ValueError(f'ENR 2.2 paragraph {_SECTION_NUMBER} not found')


def _failure(row: int, name: str, reason: str, source: str) -> dict:
    """One row failure retained in ``matz_failures.json``."""
    return {
        'row': row,
        'name': name,
        'reason': reason,
        'source': _normalise(source),
    }


def _name_and_centre(text: str) -> typing.Tuple[str, typing.Any]:
    """
    The printed name and WGS84 decimal-degree centre.

    A cell without a coordinate keeps its text as the centre instead of
    guessing one; the caller records that as a failure.
    """
    match = _COORD_RE.search(text)
    if match is None:
        return _normalise(text.split('\n')[0]), _normalise(text)
    name = text[:match.start()].strip()
    lat, lng = _parse_coordinate(match.group(0), label=name or 'MATZ')
    return _normalise(name), {'lat': lat, 'lng': lng}


def _core(text: str, row: int, name: str, failures: list) -> dict:
    """
    Core radius and limits. Unparseable text is kept as the source text.
    """
    match = _CORE_RE.search(text)
    if match is not None:
        return {
            'radius_nm': _number(match.group('radius')),
            'upper_limit': _normalise(match.group('upper')),
            'lower_limit': _strip_see_remark(match.group('lower')),
        }
    if _normalise(text).lower() == _SEE_REMARK:
        # A non-standard shape (Warton) defers its dimensions to Remarks.
        return {
            'radius_nm': _normalise(text),
            'upper_limit': _normalise(text),
            'lower_limit': _normalise(text),
        }
    failures.append(_failure(row, name, 'unparseable core radius/limits', text))
    return {
        'radius_nm': _normalise(text),
        'upper_limit': _normalise(text),
        'lower_limit': _normalise(text),
    }


def _stub(text: str, row: int, name: str, label: str,
          failures: list) -> typing.Optional[dict]:
    """
    One printed stub, or ``None`` for a dash or a ``See Remark`` reference.
    """
    value = _normalise(text)
    if value.lower() in _MISSING or value.lower() == _SEE_REMARK:
        return None

    match = _STUB_RE.match(value)
    if match is None:
        failures.append(_failure(row, name, f'unparseable {label}', text))
        return None
    return {
        'heading_true': int(match.group('heading')),
        'distance_nm': _number(match.group('distance')),
        'upper_limit': _normalise(match.group('upper')),
        'lower_limit': _strip_see_remark(match.group('lower')),
    }


def _control(cell, row: int, name: str,
             failures: list) -> typing.Tuple[
                 typing.Optional[str], typing.Optional[str], typing.List[str]]:
    """
    Controlling aerodrome, callsign and every printed frequency in the cell.
    """
    paragraphs = []
    for paragraph in cell.find_all('p') or [cell]:
        text = _normalise(_text_with_breaks(paragraph))
        if text:
            paragraphs.append(text)

    frequency_index = None
    for index, text in enumerate(paragraphs):
        if _FREQUENCY_RE.search(text):
            frequency_index = index
            break

    frequencies = _FREQUENCY_RE.findall(' '.join(paragraphs))
    if not frequencies:
        failures.append(_failure(
            row, name, 'missing frequency',
            cell.get_text(' ', strip=True)))

    controlling_unit = paragraphs[0] if paragraphs else None
    callsign = None
    if frequency_index is not None and frequency_index > 1:
        callsign = ' '.join(paragraphs[1:frequency_index])
    return controlling_unit, callsign, frequencies


def parse_enr22(html: str) -> typing.Tuple[
        typing.List[dict], typing.List[dict]]:
    """
    Parse ENR 2.2 paragraph 2.4 (MATZ participating aerodromes).

    One record is returned per table row, in page order. Distances are
    nautical miles, elevations are feet AMSL and coordinates are WGS84
    decimal degrees. Limits stay as printed (for example ``3283 FT ALT``);
    there is no AGL conversion and no polygon. Stub headings are the printed
    ``°T to AD`` values, integers.

    A row with the wrong cell count, or a field that cannot be parsed, is
    reported in the failure list and is not silently dropped. A value that
    cannot be parsed is kept as its source text. Warton's core prints
    ``See Remark`` and both its stubs are ``None``; that is a non-standard
    shape, not a dropped row.

    :param html: The eAIP ENR 2.2 HTML document.
    :return: ``(records, failures)``.
    :raises ValueError: If the paragraph, its single table or the expected
        eight-column header is missing.
    """
    soup = remove_noncurrent_amendments(
        BeautifulSoup(html, 'html.parser'))
    section = _matz_section(soup)

    tables = section.find_all('table')
    if len(tables) != 1:
        raise ValueError(
            f'ENR 2.2 paragraph {_SECTION_NUMBER}: expected one table, '
            f'found {len(tables)}')
    table = tables[0]
    rows = table.find_all('tr')
    if not rows:
        raise ValueError(
            f'ENR 2.2 paragraph {_SECTION_NUMBER}: table has no rows')

    header = rows[0].find_all(['th', 'td'], recursive=False)
    if len(header) != len(_HEADERS):
        raise ValueError(
            f'ENR 2.2 paragraph {_SECTION_NUMBER} header: expected '
            f'{len(_HEADERS)} columns, found {len(header)}')
    labels = [_normalise(_text_with_breaks(cell)) for cell in header]
    for label, expected in zip(labels, _HEADERS):
        if not label.startswith(expected):
            raise ValueError(
                f'ENR 2.2 paragraph {_SECTION_NUMBER} header: expected '
                f'{expected!r}, found {label!r}')

    records = []
    failures = []
    for row_number, row in enumerate(rows, start=1):
        cells = row.find_all(['td', 'th'], recursive=False)
        if not cells:
            continue
        if all(cell.name == 'th' for cell in cells):
            continue
        texts = [_normalise(_text_with_breaks(cell)) for cell in cells]
        if all(re.fullmatch(r'\d', text) for text in texts):
            # The page prints a 1..8 column-number row under the header.
            continue

        if len(cells) != len(_HEADERS):
            name = texts[0] if texts else ''
            failures.append(_failure(
                row_number, name,
                f'expected {len(_HEADERS)} columns, found {len(cells)}',
                ' | '.join(texts)))
            continue

        name, centre = _name_and_centre(_text_with_breaks(cells[0]))
        if not isinstance(centre, dict):
            failures.append(_failure(
                row_number, name, 'unparseable centre coordinate',
                _text_with_breaks(cells[0])))

        elevation_text = texts[1]
        if re.fullmatch(r'\d+', elevation_text):
            elevation = int(elevation_text)
        else:
            elevation = elevation_text
            failures.append(_failure(
                row_number, name, 'unparseable elevation', elevation_text))

        core = _core(_text_with_breaks(cells[2]), row_number, name, failures)
        stub_1 = _stub(_text_with_breaks(cells[3]), row_number, name,
                       '1st stub', failures)
        stub_2 = _stub(_text_with_breaks(cells[4]), row_number, name,
                       '2nd stub', failures)
        controlling_unit, callsign, frequencies = _control(
            cells[5], row_number, name, failures)

        hours = _normalise(_text_with_breaks(cells[6]))
        remarks = _normalise(_text_with_breaks(cells[7]))
        if hours.lower() in _MISSING:
            hours = None
        if remarks.lower() in _MISSING:
            remarks = None
        non_standard = bool(
            remarks and _NON_STANDARD_RE.search(remarks) is not None)

        records.append({
            'name': name,
            'icao': None,
            'centre': centre,
            'elevation_ft': elevation,
            'radius_nm': core['radius_nm'],
            'upper_limit': core['upper_limit'],
            'lower_limit': core['lower_limit'],
            'stub_1': stub_1,
            'stub_2': stub_2,
            'controlling_unit': controlling_unit,
            'callsign': callsign,
            'frequencies': frequencies,
            'hours': hours,
            'remarks': remarks,
            'non_standard': non_standard,
            'non_standard_source': remarks if non_standard else None,
        })

    return records, failures


def _military_text(cell) -> str:
    """Cell text with one newline between printed paragraphs."""
    paragraphs = [_text_with_breaks(paragraph)
                  for paragraph in cell.find_all('p')]
    paragraphs = [paragraph for paragraph in paragraphs if paragraph]
    if paragraphs:
        return '\n'.join(paragraphs)
    return _text_with_breaks(cell)


def _military_paragraphs(cell) -> typing.List[str]:
    """Non-empty printed paragraphs of one military ATZ cell."""
    paragraphs = [_normalise(_text_with_breaks(paragraph))
                  for paragraph in cell.find_all('p')]
    return [paragraph for paragraph in paragraphs if paragraph]


def _military_unit(cell) -> typing.Optional[str]:
    """The printed ``Unit Providing`` value, or ``None`` for an empty cell."""
    paragraphs = _military_paragraphs(cell)
    if paragraphs:
        return '\n'.join(paragraphs)
    text = _normalise(_military_text(cell))
    return text or None


def _military_callsign(cell) -> typing.Optional[str]:
    """
    The printed callsign, stopping before the language/hours paragraphs.

    More than one callsign paragraph is kept, separated by a newline; an empty
    callsign cell returns ``None`` while its language and hours stay readable.
    """
    paragraphs = _military_paragraphs(cell)
    if not paragraphs:
        text = _normalise(_military_text(cell))
        return text or None
    callsigns = []
    for paragraph in paragraphs:
        if _MILITARY_LANGUAGE_RE.match(paragraph):
            break
        callsigns.append(paragraph)
    return '\n'.join(callsigns) if callsigns else None


def _military_frequency(cell) -> typing.List[str]:
    """Every printed frequency in the ``Channel/Frequency`` cell, in order."""
    return _FREQUENCY_RE.findall(_military_text(cell))


def _military_atz_table(soup: BeautifulSoup):
    """The ENR 2.2 military ATZ ``table``."""
    matches = []
    for table in soup.find_all('table'):
        rows = table.find_all('tr')
        if not rows:
            continue
        header = rows[0].find_all(['th', 'td'], recursive=False)
        if len(header) != _MILITARY_COLUMNS:
            continue
        labels = [_normalise(_text_with_breaks(cell)) for cell in header]
        if ('Lateral limits' not in labels[0]
                or 'Vertical limits' not in labels[0]):
            continue
        if all(any(label.startswith(prefix) for prefix in prefixes)
               for label, prefixes in zip(labels, _MILITARY_HEADERS)):
            matches.append(table)

    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise ValueError(
            f'ENR 2.2 military ATZ table is ambiguous: {len(matches)} matches')
    raise ValueError('ENR 2.2 military ATZ table not found')


def _military_lateral(
        name: str, text: str, row: int, failures: list) -> typing.Tuple[
            typing.Optional[dict], typing.Optional[typing.Union[int, float]],
            typing.Optional[str]]:
    """
    The printed lateral limits as a centre and radius, or as source text.

    A single ``A circle, ... radius, centred at ...`` row yields a WGS84
    decimal-degree centre and the printed radius in nautical miles. A row
    built from one or more arcs has no single centre: its radius is kept and
    ``centre`` is ``None``, with the printed text returned for the record.
    """
    text = _normalise(text)
    circle = _MILITARY_CIRCLE_RE.search(text)
    if circle is not None:
        try:
            lat, lng = _parse_coordinate(
                f'{circle.group("lat")} {circle.group("lng")}', label=name)
        except ValueError as error:
            failures.append(_failure(
                row, name, f'unparseable centre coordinate: {error}', text))
            return None, _number(circle.group('radius')), None
        return ({'lat': lat, 'lng': lng},
                _number(circle.group('radius')), None)

    radii = {_number(value) for value in _MILITARY_ARC_RE.findall(text)}
    if len(radii) == 1:
        return None, radii.pop(), text

    failures.append(_failure(
        row, name, 'unparseable lateral limits', text))
    return None, None, text


def _military_limit(regex: typing.Pattern, name: str, text: str, row: int,
                    failures: list, label: str) -> typing.Optional[str]:
    """One printed vertical limit, or ``None`` when it cannot be read."""
    match = regex.search(text)
    if match is None:
        failures.append(_failure(
            row, name, f'unparseable {label}', text))
        return None
    return _normalise(match.group('value'))


def _military_hours(cell, name: str, row: int,
                    failures: list) -> typing.Optional[str]:
    """The hours paragraph after the callsign and language paragraphs."""
    paragraphs = _military_paragraphs(cell)
    for index, paragraph in enumerate(paragraphs[:-1]):
        if _MILITARY_LANGUAGE_RE.match(paragraph):
            return paragraphs[index + 1]
    if len(paragraphs) >= 3:
        return paragraphs[2]
    failures.append(_failure(
        row, name, 'unparseable hours', _text_with_breaks(cell)))
    return None


def _military_remarks(cell) -> typing.Optional[str]:
    """Remarks with printed sentence and paragraph breaks kept."""
    text = _military_text(cell)
    if not text or _normalise(text).lower() in _MISSING:
        return None
    return text


def parse_military_atzs(
        html: str, civil_atz_names: typing.Iterable[str] = ()
) -> typing.Tuple[typing.List[dict], typing.List[dict]]:
    """
    Parse the ENR 2.2 military ATZ table.

    One record is returned per printed ATZ row, in page order. Non-ATZ rows
    in the same table (FRA and reduced-coordination areas) are ignored, as
    are the header and the printed column-number row. Coordinates are WGS84
    decimal degrees and ``radius_nm`` is the printed radius in nautical
    miles (the page uses both 2.0 and 2.5 NM). Vertical limits stay as
    printed (for example ``2032 FT ALT``); there is no AGL conversion.

    ``unit`` and ``callsign`` keep their printed text (``callsign`` stops
    before the language and hours paragraphs), or ``None`` when the cell is
    empty. ``frequency`` is every printed frequency in the
    ``Channel/Frequency`` cell as MHz text, in order; an empty cell gives
    ``[]``. Several values in one cell are kept.

    A circular row has ``centre`` ``{'lat', 'lng'}``, ``radius_nm`` and no
    ``lateral_limits``. A row whose lateral limit is printed as one or more
    arcs has a null ``centre``, its printed radius and the printed sentence
    in ``lateral_limits``; the shape is not guessed. A row that cannot be
    read is kept when possible and reported in the failure list, which never
    stops the remaining rows.

    ``civil_atz_names`` is the list of names already exported from AD 2.17.
    An exact case- and spacing-insensitive match is reported in the failure
    list as a name collision; the military record stays in its own file.

    :param html: The eAIP ENR 2.2 HTML document.
    :param civil_atz_names: Civil ATZ names already exported from AD 2.17.
    :return: ``(records, failures)``.
    :raises ValueError: If the table or its five-column header is missing or
        ambiguous.
    """
    soup = remove_noncurrent_amendments(
        BeautifulSoup(html, 'html.parser'))
    table = _military_atz_table(soup)
    rows = table.find_all('tr')
    if not rows:
        raise ValueError('ENR 2.2 military ATZ table has no rows')

    header = rows[0].find_all(['th', 'td'], recursive=False)
    labels = [_normalise(_text_with_breaks(cell)) for cell in header]
    for label, prefixes in zip(labels, _MILITARY_HEADERS):
        if not any(label.startswith(prefix) for prefix in prefixes):
            raise ValueError(
                f'ENR 2.2 military ATZ header: expected '
                f'{prefixes[0]!r}, found {label!r}')

    civil = {_normalise_name(name) for name in civil_atz_names}
    records = []
    failures = []
    for row_number, row in enumerate(rows, start=1):
        cells = row.find_all(['td', 'th'], recursive=False)
        if not cells:
            continue
        if all(cell.name == 'th' for cell in cells):
            continue

        texts = [_military_text(cell) for cell in cells]
        normalised = [_normalise(text) for text in texts]
        if all(re.fullmatch(r'\d', text) for text in normalised if text):
            # The page prints a 1..5 column-number row under the header.
            continue

        lines = [line.strip() for line in texts[0].splitlines()
                 if line.strip()]
        name = _normalise(lines[0]) if lines else ''
        if not name.upper().endswith(' ATZ'):
            # FRA, reduced-coordination and other non-ATZ rows share the table.
            continue

        if len(cells) != _MILITARY_COLUMNS:
            failures.append(_failure(
                row_number, name,
                f'expected {_MILITARY_COLUMNS} columns, found {len(cells)}',
                ' | '.join(normalised)))
            continue

        try:
            centre, radius, lateral_limits = _military_lateral(
                name, texts[0], row_number, failures)
            upper_limit = _military_limit(
                _MILITARY_UPPER_RE, name, normalised[0], row_number,
                failures, 'upper limit')
            lower_limit = _military_limit(
                _MILITARY_LOWER_RE, name, normalised[0], row_number,
                failures, 'lower limit')
            class_match = _MILITARY_CLASS_RE.search(normalised[0])
            if class_match is None:
                failures.append(_failure(
                    row_number, name, 'unparseable class', normalised[0]))
                class_ = None
            else:
                class_ = _normalise(class_match.group('value')).upper()
            unit = _military_unit(cells[1])
            callsign = _military_callsign(cells[2])
            frequency = _military_frequency(cells[3])
            hours = _military_hours(cells[2], name, row_number, failures)
        except Exception as error:  # noqa: BLE001 - keep the other rows
            failures.append(_failure(
                row_number, name, f'row failed to parse: {error}',
                ' | '.join(normalised)))
            continue

        if _normalise_name(name) in civil:
            failures.append(_failure(
                row_number, name, 'name collision with civil ATZ', texts[0]))

        record = {
            'name': name,
            'centre': centre,
            'radius_nm': radius,
            'upper_limit': upper_limit,
            'lower_limit': lower_limit,
            'class': class_,
            'unit': unit,
            'callsign': callsign,
            'frequency': frequency,
            'hours': hours,
            'remarks': _military_remarks(cells[4]),
            'source': MILITARY_ATZ_SOURCE,
        }
        if lateral_limits is not None:
            record['lateral_limits'] = lateral_limits
        records.append(record)

    return records, failures


def _normalise_name(name: str) -> str:
    """Case- and spacing-insensitive name for exact matching only."""
    return _normalise(name).casefold()


def _codes(value: typing.Any) -> typing.List[str]:
    """Non-empty ICAO-like strings from one exported name record."""
    codes = []
    for key in ('id', 'icao'):
        code = value.get(key) if isinstance(value, dict) else None
        if isinstance(code, str) and code.strip():
            codes.append(code.strip().upper())
    return codes


def match_icao(name: str,
               airfields: typing.Iterable[dict] = (),
               vfr_sites: typing.Iterable[dict] = ()) -> typing.Optional[str]:
    """
    Return the ICAO code for an exact normalised name match, else ``None``.

    Only case and spacing are normalised. There is no fuzzy matching and no
    alias table. Every matching record in ``airfields`` and ``vfr_sites``
    contributes its non-empty ``id`` and ``icao`` values. A name with no
    code, or with conflicting codes, returns ``None``.
    """
    target = _normalise_name(name)
    codes = set()
    for record in airfields:
        if isinstance(record, dict) and _normalise_name(record.get('name', '')) == target:
            codes.update(_codes(record))
    for record in vfr_sites:
        if isinstance(record, dict) and _normalise_name(record.get('name', '')) == target:
            codes.update(_codes(record))
    return codes.pop() if len(codes) == 1 else None

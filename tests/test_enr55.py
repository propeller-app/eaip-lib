import json
import pathlib
import tempfile
import unittest

from eaip.enr55 import parse_enr55, parse_enr55_geometry, parse_enr55_types
from eaip.export import (export_aerial_sites, link_heliport_overlaps,
                         write_aerial_sites_file)


def _span(value, tag):
    return (f'<span class="SD">{value}</span>'
            f'<span class="sdParams" style="display: none;">{tag}</span>')


def _limit(label, value, key, uom=None, code=None):
    parts = [f'<p>{label} ']
    if uom == 'FL':
        parts.append(_span(uom, f'TAIRSPACE_VOLUME;UOM_DIST_VER_{key}'))
        parts.append(' ')
        parts.append(_span(value, f'TAIRSPACE_VOLUME;VAL_DIST_VER_{key}'))
    else:
        parts.append(_span(value, f'TAIRSPACE_VOLUME;VAL_DIST_VER_{key}'))
        if uom is not None:
            parts.append(' ')
            parts.append(_span(uom, f'TAIRSPACE_VOLUME;UOM_DIST_VER_{key}'))
    if code is not None:
        parts.append(' ')
        parts.append(_span(code, f'TAIRSPACE_VOLUME;CODE_DIST_VER_{key}'))
    parts.append('</p>')
    return ''.join(parts)


def _limits(upper='-', lower='SFC', upper_uom=None, lower_uom=None,
            upper_code=None, lower_code=None):
    return ('<td>' + _limit('Upper limit:', upper, 'UPPER', upper_uom,
                            upper_code)
            + _limit('Lower limit:', lower, 'LOWER', lower_uom, lower_code)
            + '</td>')


def _point(name, row_id, lat='510000N', lng='0010000W'):
    return ('<td>'
            f'<p>{_span(name, f"TAIRSPACE;TXT_NAME;{row_id}")}</p>'
            f'<p>{_span(lat, f"TAIRSPACE_VERTEX;GEO_LAT;{row_id}")} '
            f'{_span(lng, f"TAIRSPACE_VERTEX;GEO_LONG;{row_id}")}</p>'
            '</td>')


def _circle(name, row_id, radius='2', unit='NM',
            lat='520000N', lng='0003000E'):
    return ('<td>'
            f'<p>{_span(name, f"TAIRSPACE;TXT_NAME;{row_id}")}</p>'
            f'<p>A circle, {_span(radius, "TAIRSPACE_VERTEX;VAL_RADIUS_ARC;1")} '
            f'{_span(unit, "TAIRSPACE_VERTEX;UOM_RADIUS_ARC;1")} radius, '
            f'centred at '
            f'{_span(lat, "TAIRSPACE_VERTEX;GEO_LAT_ARC;1")} '
            f'{_span(lng, "TAIRSPACE_VERTEX;GEO_LONG_ARC;1")}</p>'
            '</td>')


def _operator(text):
    if text is None:
        return '<td><p>-</p></td>'
    return ('<td><p>' + _span(text, 'TAIRSPACE;ANNOTATION:1.eng;1')
            + '</p></td>')


def _remarks(remarks=None, activation=(), hours=None):
    parts = ['<td>']
    if remarks is not None:
        parts.append('<p>'
                     + _span(remarks, 'TAIRSPACE;ANNOTATION:2.eng;1')
                     + '</p>\n')
    if activation:
        parts.append('<p></p>\n')
        parts.append('<p>Hours: '
                     + _span(activation[0],
                             'TAIRSPACE_ACTIVATION;ANNOTATION:3.eng;1')
                     + '</p>\n')
        for value in activation[1:]:
            parts.append('<p>'
                         + _span(value,
                                 'TAIRSPACE_ACTIVATION;ANNOTATION:4.eng;1')
                         + '</p>\n')
    elif hours is not None:
        parts.append(f'<p>Hours: {hours}</p>\n')
    parts.append('</td>')
    return ''.join(parts)


def _row(row_id, lateral, limits, operator, remarks):
    return ('<tr row_id="' + row_id + '">' + lateral + limits + operator
            + remarks + '</tr>')


def _document(rows):
    return ('<html><body><div id="ENR-5.5"><table><thead>'
            '<tr><th>Designation<br/>Lateral limits</th>'
            '<th>Vertical Limits</th><th>Operator/User<br/>Tel No</th>'
            '<th>Remarks<br/>Activity times</th></tr>'
            '<tr><th>1</th><th>2</th><th>3</th><th>4</th></tr>'
            '</thead><tbody>' + ''.join(rows) + '</tbody></table>'
            '</div></body></html>')


SITE_ROWS = [
    _row('100', _point('ALPHA GLIDER SITE (W)', '100'),
         _limits('2000', 'SFC', upper_uom='FT', upper_code='AGL'),
         _operator('Phone: 01234 567890.'),
         _remarks('Freq: 123.450.\nSite elevation: 120 FT AMSL.\nVFR ID: R7',
                  hours='HJ')),
    _row('101', _point('BRAVO MICROLIGHT SITE', '101'),
         _limits(lower='-'), _operator(None),
         _remarks('Site elevation: SL.')),
    _row('102', _point('CHARLIE HOSPITAL HELICOPTER LANDING SITE', '102'),
         _limits(), _operator(None), _remarks(None)),
    _row('103', _circle('DELTA KITE FLYING SITE', '103'),
         _limits(), _operator(None), _remarks(None)),
    _row('104', _point('ECHO MODEL AIRCRAFT FLYING SITE', '104'),
         _limits(), _operator(None), _remarks(None)),
    _row('105', _point('FOXTROT PARACHUTE SITE', '105'),
         _limits(), _operator(None), _remarks(None)),
    _row('106', _point('GOLF TRAINING AERODROME', '106'),
         _limits(), _operator(None), _remarks(None)),
    _row('107', _point('HOTEL HELIPORT', '107'),
         _limits(), _operator(None), _remarks(None)),
    _row('108', _point('INDIA HANGGLIDER SITE', '108'),
         _limits(), _operator(None), _remarks(None)),
    _row('109', _point('JULIET UNUSUAL ACT AERODROME', '109'),
         _limits(), _operator(None), _remarks(None)),
    _row('110', _point('KILO ROCKET SITE', '110'),
         _limits(), _operator(None), _remarks(None)),
    _row('111', _point('LIMA BALLOON LAUNCH SITE', '111'),
         _limits(), _operator(None), _remarks(None)),
    _row('112', _point('CULTER HELIPORT TRAINING AERODROME', '112'),
         _limits(), _operator(None), _remarks(None)),
    _row('113', _point('MIKE GLIDER SITE (T)', '113'),
         _limits(), _operator(None), _remarks(None)),
    _row('114', _point('OSCAR GLIDER SITE (W AND T)', '114'),
         _limits('3000', 'SFC', upper_uom='FT', upper_code='AGL'),
         _operator(None), _remarks(None)),
    _row('115', _point('PAPA GLIDER SITE (W & T)', '115'),
         _limits('2500', 'SFC', upper_uom='FT', upper_code='AGL'),
         _operator(None), _remarks(None)),
    _row('116', _point('QUEBEC GLIDER SITE (W)', '116'),
         _limits('130', 'SFC', upper_uom='FL'), _operator(None),
         _remarks(None)),
    _row('117', _point('ROMEO GLIDER SITE (W)', '117'),
         _limits('2000', 'SFC', upper_uom='FT', upper_code='ALT'),
         _operator(None), _remarks(None)),
    _row('118', _point('VICTOR GLIDER SITE', '118', lng='0010001W'),
         _limits(), _operator(None), _remarks(None)),
    _row('119', _point('VICTOR GLIDER SITE', '119', lng='0010002W'),
         _limits(), _operator(None), _remarks(None)),
]

EXTRA_ROWS = [
    # Unknown designation: report it, do not export it as a site.
    _row('900', _point('SIERRA MYSTERY SITE', '900'),
         _limits(), _operator(None), _remarks(None)),
    # Bad geometry: the row has a name but no printable coordinate.
    '<tr row_id="902"><td><p>'
    + _span('UNIFORM GLIDER SITE', 'TAIRSPACE;TXT_NAME;902')
    + '</p><p>not a coordinate</p></td>'
    + _limits() + _operator(None) + _remarks(None) + '</tr>',
    # Wrong cell count.
    '<tr row_id="901"><td>broken</td><td></td><td></td></tr>',
    # Missing TXT_NAME.
    '<tr row_id="903"><td><p>NO NAME</p></td>'
    + _limits() + _operator(None) + _remarks(None) + '</tr>',
]

HTML = _document(SITE_ROWS + EXTRA_ROWS)


class TestParseEnr55(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.records, cls.failures = parse_enr55(HTML)
        cls.by_name = {record['name']: record for record in cls.records}

    def test_record_and_row_failure_counts(self):
        self.assertEqual(len(self.records), 22)
        self.assertEqual(len(self.failures), 2)
        self.assertEqual([failure['row_id'] for failure in self.failures],
                         ['901', '903'])

    def test_document_order(self):
        self.assertEqual(self.records[0]['row_id'], '100')
        self.assertEqual(self.records[19]['row_id'], '119')
        self.assertEqual([record['row_id'] for record in self.records[-2:]],
                         ['900', '902'])

    def test_point_record(self):
        record = self.by_name['ALPHA GLIDER SITE (W)']
        self.assertEqual(record['row_id'], '100')
        self.assertEqual(record['boundary_text'], '510000N 0010000W')
        self.assertEqual(record['limits']['upper'], {
            'value': '2000', 'uom': 'FT', 'code': 'AGL',
            'annotation': None, 'text': '2000 FT AGL'})
        self.assertEqual(record['limits']['lower'], {
            'value': 'SFC', 'uom': None, 'code': None,
            'annotation': None, 'text': 'SFC'})
        self.assertEqual(record['operator'], 'Phone: 01234 567890.')
        self.assertEqual(record['remarks'],
                         'Freq: 123.450.\nSite elevation: 120 FT AMSL.\n'
                         'VFR ID: R7')
        self.assertEqual(record['activity_times'], ['Hours: HJ'])

    def test_circle_record(self):
        record = self.by_name['DELTA KITE FLYING SITE']
        self.assertEqual(record['boundary_text'],
                         'A circle, 2 NM radius, centred at 520000N 0003000E')
        self.assertIsNone(record['operator'])

    def test_activation_spans_are_collected(self):
        records, _ = parse_enr55(_document([
            _row('200', _point('ACTIVATION GLIDER SITE', '200'),
                 _limits(), _operator(None),
                 _remarks('Activity notified on the day.',
                          activation=('SR-SS.', 'Activated by NOTAM.'))),
        ]))
        self.assertEqual(records[0]['activity_times'],
                         ['SR-SS.', 'Activated by NOTAM.'])

    def test_no_times_is_an_empty_list(self):
        self.assertEqual(self.by_name['CHARLIE HOSPITAL HELICOPTER LANDING '
                                      'SITE']['activity_times'], [])


class TestGeometry(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        records, _ = parse_enr55(HTML)
        cls.records = {record['name']: record for record in records}

    def test_point(self):
        geometry = parse_enr55_geometry(
            self.records['ALPHA GLIDER SITE (W)'])
        self.assertEqual(geometry, {
            'shape': 'point',
            'location': {'lat': 51.0, 'lng': -1.0},
        })

    def test_circle(self):
        geometry = parse_enr55_geometry(
            self.records['DELTA KITE FLYING SITE'])
        self.assertEqual(geometry['shape'], 'circle')
        self.assertEqual(geometry['centre'], {'lat': 52.0, 'lng': 0.5})
        self.assertEqual(geometry['radius_nm'], 2.0)
        self.assertEqual(geometry['radius_printed'], '2')
        self.assertEqual(geometry['radius_unit'], 'NM')
        self.assertEqual(len(geometry['boundary']), 121)
        self.assertEqual(geometry['boundary'][0], geometry['boundary'][-1])

    def test_bad_coordinate_raises(self):
        with self.assertRaises(ValueError):
            parse_enr55_geometry(self.records['UNIFORM GLIDER SITE'])


class TestTypes(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        records, _ = parse_enr55(HTML)
        cls.typed = {record['name']: record
                     for record in parse_enr55_types(records)}

    def test_every_activity_type(self):
        expected = {
            'ALPHA GLIDER SITE (W)': 'glider',
            'BRAVO MICROLIGHT SITE': 'microlight',
            'CHARLIE HOSPITAL HELICOPTER LANDING SITE': 'hospital',
            'DELTA KITE FLYING SITE': 'kite',
            'ECHO MODEL AIRCRAFT FLYING SITE': 'model',
            'FOXTROT PARACHUTE SITE': 'parachute',
            'GOLF TRAINING AERODROME': 'training',
            'HOTEL HELIPORT': 'heliport',
            'INDIA HANGGLIDER SITE': 'hangglider',
            'JULIET UNUSUAL ACT AERODROME': 'unusual',
            'KILO ROCKET SITE': 'rocket',
            'LIMA BALLOON LAUNCH SITE': 'balloon',
            'CULTER HELIPORT TRAINING AERODROME': 'training',
        }
        for name, activity_type in expected.items():
            self.assertEqual(self.typed[name]['activity_type'], activity_type,
                             name)

    def test_hangglider_is_not_a_glider(self):
        self.assertEqual(self.typed['INDIA HANGGLIDER SITE']['activity_type'],
                         'hangglider')
        self.assertEqual(self.typed['ALPHA GLIDER SITE (W)']['activity_type'],
                         'glider')

    def test_unknown_name_is_none(self):
        self.assertIsNone(self.typed['SIERRA MYSTERY SITE']['activity_type'])

    def test_winch_and_aerotow_flags(self):
        alpha = self.typed['ALPHA GLIDER SITE (W)']
        self.assertIs(alpha['winch'], True)
        self.assertIs(alpha['aerotow'], False)
        self.assertEqual(alpha['winch_max_altitude_ft_agl'], 2000)

        mike = self.typed['MIKE GLIDER SITE (T)']
        self.assertIs(mike['winch'], False)
        self.assertIs(mike['aerotow'], True)
        self.assertIsNone(mike['winch_max_altitude_ft_agl'])

        for name in ('OSCAR GLIDER SITE (W AND T)',
                     'PAPA GLIDER SITE (W & T)'):
            self.assertIs(self.typed[name]['winch'], True, name)
            self.assertIs(self.typed[name]['aerotow'], True, name)

    def test_winch_max_altitude_only_for_ft_agl(self):
        self.assertEqual(
            self.typed['OSCAR GLIDER SITE (W AND T)']
            ['winch_max_altitude_ft_agl'], 3000)
        self.assertIsNone(
            self.typed['QUEBEC GLIDER SITE (W)']
            ['winch_max_altitude_ft_agl'])
        self.assertIsNone(
            self.typed['ROMEO GLIDER SITE (W)']
            ['winch_max_altitude_ft_agl'])

    def test_site_elevation_and_vfr_id(self):
        alpha = self.typed['ALPHA GLIDER SITE (W)']
        self.assertEqual(alpha['site_elevation_ft'], 120)
        self.assertEqual(alpha['vfr_id'], 'R7')
        bravo = self.typed['BRAVO MICROLIGHT SITE']
        self.assertIsNone(bravo['site_elevation_ft'])
        self.assertIsNone(bravo['vfr_id'])


class TestExport(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.records, cls.parse_failures = parse_enr55(HTML)
        cls.sites, cls.export_failures = export_aerial_sites(
            cls.records, source='ENR-5.5 TEST')

    def test_counts(self):
        self.assertEqual(len(self.sites), 20)
        self.assertEqual(len(self.export_failures), 2)
        self.assertEqual(
            [failure['name'] for failure in self.export_failures],
            ['SIERRA MYSTERY SITE', 'UNIFORM GLIDER SITE'])

    def test_schema(self):
        site = next(site for site in self.sites
                    if site['name'] == 'ALPHA GLIDER SITE (W)')
        self.assertEqual(set(site), {
            'row_id', 'name', 'activity_type', 'geometry', 'upper_limit',
            'lower_limit', 'operator', 'remarks', 'activity_times', 'winch',
            'aerotow', 'winch_max_altitude_ft_agl', 'site_elevation_ft',
            'vfr_id', 'source',
        })
        self.assertEqual(site['activity_type'], 'glider')
        self.assertEqual(site['geometry'], {
            'shape': 'point', 'location': {'lat': 51.0, 'lng': -1.0}})
        self.assertEqual(site['upper_limit'], {
            'value': '2000', 'uom': 'FT', 'code': 'AGL',
            'text': '2000 FT AGL'})
        self.assertEqual(site['lower_limit'], {
            'value': 'SFC', 'uom': None, 'code': None, 'text': 'SFC'})
        self.assertEqual(site['source'], 'ENR-5.5 TEST')

    def test_dash_limits_and_operator(self):
        site = next(site for site in self.sites
                    if site['name'] == 'BRAVO MICROLIGHT SITE')
        self.assertEqual(site['upper_limit'], {
            'value': '-', 'uom': None, 'code': None, 'text': '-'})
        self.assertEqual(site['lower_limit'], {
            'value': '-', 'uom': None, 'code': None, 'text': '-'})
        self.assertIsNone(site['operator'])

    def test_duplicate_names_are_kept(self):
        victor = [site for site in self.sites
                  if site['name'] == 'VICTOR GLIDER SITE']
        self.assertEqual(len(victor), 2)
        self.assertEqual({site['row_id'] for site in victor}, {'118', '119'})

    def test_circle_site(self):
        site = next(site for site in self.sites
                    if site['name'] == 'DELTA KITE FLYING SITE')
        self.assertEqual(site['geometry']['shape'], 'circle')
        self.assertEqual(site['geometry']['radius_nm'], 2.0)

    def test_unknown_and_bad_rows_are_not_silently_dropped(self):
        names = {failure['name'] for failure in self.export_failures}
        self.assertEqual(names, {'SIERRA MYSTERY SITE',
                                 'UNIFORM GLIDER SITE'})
        self.assertNotIn('SIERRA MYSTERY SITE',
                         {site['name'] for site in self.sites})
        self.assertNotIn('UNIFORM GLIDER SITE',
                         {site['name'] for site in self.sites})

    def test_write_files(self):
        with tempfile.TemporaryDirectory() as directory:
            result = write_aerial_sites_file(
                HTML, directory, source='ENR-5.5 TEST')
            self.assertEqual(len(result['aerial_sites']), 20)
            self.assertEqual(len(result['failures']), 4)
            for filename, key in (('aerial_sites.json', 'aerial_sites'),
                                  ('aerial_sites_failures.json', 'failures')):
                path = pathlib.Path(directory) / filename
                self.assertTrue(path.is_file(), filename)
                self.assertEqual(json.loads(path.read_text(encoding='utf-8')),
                                 result[key])


def _heliport_aerial(name, lat, lng, row_id='1', activity='hospital'):
    return {
        'row_id': row_id,
        'name': name,
        'activity_type': activity,
        'geometry': {'shape': 'point',
                     'location': {'lat': lat, 'lng': lng}},
        'vfr_id': 'H7',
    }


def _heliport_vfr(name, lat, lng, site_type='HELI'):
    return {
        'name': name,
        'type': site_type,
        'location': {'lat': lat, 'lng': lng},
        'ident': None,
    }


class TestHeliportOverlap(unittest.TestCase):

    def test_matching_name_and_near_coordinates_get_the_same_key(self):
        aerial = [_heliport_aerial(
            'BRISTOL SOUTHMEAD HOSPITAL HELICOPTER LANDING SITE',
            51.493611111111115, -2.5925000000000002)]
        vfr = [_heliport_vfr(
            'Southmead Hospital', 51.493675, -2.592541666666667)]
        linked_aerial, linked_vfr, matches = link_heliport_overlaps(
            aerial, vfr)
        self.assertEqual(len(matches), 1)
        self.assertEqual(linked_aerial[0]['dedupe_key'],
                         linked_vfr[0]['dedupe_key'])
        self.assertTrue(
            linked_aerial[0]['dedupe_key'].startswith('heliport:SOUTHMEAD:'))
        self.assertIn('51.49364,-2.59252',
                      linked_aerial[0]['dedupe_key'])
        self.assertNotIn('dedupe_key', aerial[0])
        self.assertNotIn('dedupe_key', vfr[0])
        self.assertAlmostEqual(matches[0]['distance_nm'], 0.004, places=3)
        self.assertEqual(matches[0]['aerial_site']['name'], aerial[0]['name'])
        self.assertEqual(matches[0]['vfr_site']['name'], vfr[0]['name'])

    def test_name_and_coordinate_rules_are_both_required(self):
        aerial = [
            _heliport_aerial('ALPHA HOSPITAL HELICOPTER LANDING SITE',
                             51.0, -1.0, '1'),
            _heliport_aerial('BRAVO HOSPITAL HELICOPTER LANDING SITE',
                             52.0, -2.0, '2'),
            _heliport_aerial('CHARLIE HELIPORT', 53.0, -3.0, '3',
                             activity='heliport'),
            _heliport_aerial('DELTA HOSPITAL HELICOPTER LANDING SITE',
                             54.0, -4.0, '4'),
        ]
        vfr = [
            _heliport_vfr('Different Name', 51.0, -1.0),
            _heliport_vfr('Bravo Hospital', 52.1, -2.0),
            _heliport_vfr('Charlie Heliport', 53.0, -3.0),
            _heliport_vfr('Delta Hospital', 54.0, -4.0, site_type='AD'),
        ]
        linked_aerial, linked_vfr, matches = link_heliport_overlaps(
            aerial, vfr)
        self.assertEqual(matches, [])
        self.assertTrue(all('dedupe_key' not in site
                            for site in linked_aerial + linked_vfr))

    def test_ambiguous_candidates_are_not_guessed(self):
        aerial = [_heliport_aerial(
            'AMBIGUOUS HOSPITAL HELICOPTER LANDING SITE', 51.0, -1.0)]
        vfr = [_heliport_vfr('Ambiguous Hospital', 51.0, -1.0),
               _heliport_vfr('Ambiguous Hospital Heliport', 51.00001, -1.0)]
        _, _, matches = link_heliport_overlaps(aerial, vfr)
        self.assertEqual(matches, [])

    def test_unrelated_records_are_preserved_unchanged(self):
        aerial = [_heliport_aerial('ALPHA HOSPITAL', 51.0, -1.0),
                  _heliport_aerial('OTHER GLIDER SITE', 52.0, -2.0,
                                   activity='glider')]
        vfr = [_heliport_vfr('Alpha Hospital', 51.0001, -1.0)]
        linked_aerial, linked_vfr, matches = link_heliport_overlaps(
            aerial, vfr)
        self.assertEqual(len(matches), 1)
        self.assertEqual(linked_aerial[0]['dedupe_key'],
                         linked_vfr[0]['dedupe_key'])
        self.assertNotIn('dedupe_key', linked_aerial[1])
        self.assertEqual(len(linked_aerial), 2)
        self.assertEqual(len(linked_vfr), 1)


if __name__ == '__main__':
    unittest.main()

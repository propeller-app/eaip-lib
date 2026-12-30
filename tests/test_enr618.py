"""Offline tests for the ENR 6-18 altimeter setting region chart."""

import json
import math
import pathlib
import tempfile
import unittest
from unittest import mock

from shapely.geometry import LineString

from eaip import enr618, fetch


class ChartUrlTests(unittest.TestCase):
    def test_index_link_is_resolved_dynamically(self):
        html = ('<html><body><div id="ENR-6">'
                '<a href="../../graphics/999999.pdf">ENR&nbsp;6-18</a>'
                '<a href="../../graphics/111111.pdf">ENR&nbsp;6-19</a>'
                '</div></body></html>')
        url = enr618.parse_enr6_chart_url(
            html, 'https://example.test/2026/html/eAIP/EG-ENR-6-en-GB.html')
        self.assertEqual(
            url, 'https://example.test/2026/graphics/999999.pdf')

    def test_index_requires_enr_6_and_link(self):
        with self.assertRaises(ValueError):
            enr618.parse_enr6_chart_url(
                '<div id="ENR-1.6"></div>',
                'https://example.test/html/EG-ENR-6-en-GB.html')
        with self.assertRaises(ValueError):
            enr618.parse_enr6_chart_url(
                '<div id="ENR-6"></div>',
                'https://example.test/html/EG-ENR-6-en-GB.html')

    def test_aero_info_date_parser(self):
        self.assertEqual(
            enr618.parse_aero_info_date('AERO INFO DATE 05 SEP 25'),
            '2025-09-05')


class CoordinateTests(unittest.TestCase):
    def test_enr_1_7_has_exactly_twenty_regions_without_scottish(self):
        self.assertEqual(len(enr618.EXPECTED_REGIONS), 20)
        self.assertEqual(
            set(enr618.EXPECTED_REGIONS),
            {'BELFAST', 'BARNSLEY', 'CHATHAM', 'COTSWOLD', 'HOLYHEAD',
             'HUMBER', 'MARLIN', 'ORKNEY', 'PETREL', 'PORTLAND', 'PORTREE',
             'PUFFIN', 'RATTRAY', 'SCILLIES', 'SHETLAND', 'SKERRY', 'SKUA',
             'TYNE', 'WESSEX', 'YARMOUTH'})
        self.assertNotIn('SCOTTISH', enr618.EXPECTED_REGIONS)

    def test_coordinate_formats(self):
        self.assertAlmostEqual(enr618.parse_latitude('493400N'), 49 + 34 / 60)
        self.assertAlmostEqual(enr618.parse_latitude('335000S'), -(33 + 50 / 60))
        self.assertEqual(enr618.parse_longitude('0000000'), 0.0)
        self.assertAlmostEqual(enr618.parse_longitude('0042722W'), -(4 + 27 / 60 + 22 / 3600))

    def test_pairs_lat_with_longitude_below(self):
        def ch(text, x, top):
            return {'text': text, 'x0': x, 'x1': x + 5 * len(text),
                    'top': top, 'bottom': top + 7}
        chars = []
        for i, c in enumerate('493400N'):
            chars.append(ch(c, 10 + i * 5, 10))
        for i, c in enumerate('0042722W'):
            chars.append(ch(c, 12 + i * 5, 17))
        pairs = enr618.pair_coordinate_chars(chars)
        self.assertEqual(len(pairs), 1)
        self.assertEqual(pairs[0]['lat_text'], '493400N')
        self.assertEqual(pairs[0]['lon_text'], '0042722W')

    def test_pairing_audit_reports_ambiguity_and_unpaired_longitudes(self):
        def ch(text, x, top):
            return {'text': text, 'x0': x, 'x1': x + 5 * len(text),
                    'top': top, 'bottom': top + 7}
        chars = []
        for i, c in enumerate('493400N'):
            chars.append(ch(c, 10 + i * 5, 10))
        for top in (17, 21):
            for i, c in enumerate('0042722W'):
                chars.append(ch(c, 12 + i * 5, top))
        for i, c in enumerate('0010922W'):
            chars.append(ch(c, 100 + i * 5, 50))
        audit = enr618.audit_coordinate_pairing(chars)
        self.assertEqual(audit['latitude_runs'], 1)
        self.assertEqual(audit['longitude_runs'], 3)
        self.assertEqual(audit['paired'], 1)
        self.assertEqual(len(audit['ambiguous_pairs']), 1)
        self.assertEqual(audit['ambiguous_pairs'][0]['lat_text'], '493400N')
        self.assertEqual(audit['ambiguous_pairs'][0]['candidates'], 2)
        self.assertEqual(
            [entry['text'] for entry in audit['unpaired_longitudes']],
            ['0042722W', '0010922W'])


def _synthetic_graticule(params, lats=(50.0, 51.0, 52.0, 53.0, 54.0),
                         lons=(-6.0, -5.0, -4.0, -3.0, -2.0, -1.0, 0.0),
                         steps=120, y_shift=None):
    """Build invented parallels and meridians from a known TM model."""
    parallels = []
    for lat_index, lat in enumerate(lats):
        points = []
        for index in range(steps + 1):
            lon = lons[0] + (lons[-1] - lons[0]) * index / steps
            x, y = enr618.forward_tm(lat, lon, params)
            if y_shift is not None and lat_index == y_shift[0]:
                y += y_shift[1]
            points.append((x, y))
        parallels.append({'lat': lat, 'line': LineString(points)})
    meridians = []
    for lon in lons:
        points = []
        for index in range(steps + 1):
            lat = lats[0] + (lats[-1] - lats[0]) * index / steps
            points.append(enr618.forward_tm(lat, lon, params))
        meridians.append({'lon': lon, 'line': LineString(points)})
    return {'parallels': parallels, 'meridians': meridians}


class ProjectionTests(unittest.TestCase):
    # Parameters from the L17c independent PDF graticule audit, used only to
    # check the forward/inverse convention against a known page point.
    REFERENCE_PARAMS = (5.66602163e-4, -1.98898018, 375.643330,
                        4048.73784)

    def test_transverse_mercator_projection_round_trip(self):
        params = (5.8e-4, -2.3, 320.0, 3900.0)
        for lat, lon in ((55.5, -3.2), (60.0, 1.5), (50.0, -8.0)):
            x, y = enr618.forward_tm(lat, lon, params)
            back = enr618.inverse_tm(x, y, params)
            self.assertAlmostEqual(back[0], lat, places=7)
            self.assertAlmostEqual(back[1], lon, places=7)

    def test_reference_tm_point_and_pixels_per_nm(self):
        x, y = enr618.forward_tm(55.0, -2.0, self.REFERENCE_PARAMS)
        self.assertAlmostEqual(x, 375.243799, places=5)
        self.assertAlmostEqual(y, 594.293388, places=5)
        self.assertAlmostEqual(
            enr618._pixels_per_nm(self.REFERENCE_PARAMS),
            1.0511754376786198, places=10)

    def test_graticule_extraction_assigns_degree_labels_and_dedupes(self):
        class FakePage:
            width = 400.0
            height = 400.0
            curves = [
                {'pts': [(0, 50), (400, 50)], 'linewidth': 0.5,
                 'stroke': True, 'dash': ([], 0)},
                {'pts': [(0, 350), (400, 350)], 'linewidth': 0.5,
                 'stroke': True, 'dash': ([], 0)},
                {'pts': [(100, 0), (100, 400)], 'linewidth': 0.5,
                 'stroke': True, 'dash': ([], 0)},
                {'pts': [(200, 0), (200, 400)], 'linewidth': 0.5,
                 'stroke': True, 'dash': ([], 0)},
                {'pts': [(300, 0), (300, 400)], 'linewidth': 0.5,
                 'stroke': True, 'dash': ([], 0)},
                # Duplicate meridian and a short non-graticule curve.
                {'pts': [(300, 0), (300, 400)], 'linewidth': 0.5,
                 'stroke': True, 'dash': ([], 0)},
                {'pts': [(10, 10), (20, 20)], 'linewidth': 0.5,
                 'stroke': True, 'dash': ([], 0)},
            ]
        words = [
            {'text': '5200N', 'x0': 2, 'x1': 20, 'top': 45, 'bottom': 50},
            {'text': '5100N', 'x0': 2, 'x1': 20, 'top': 345, 'bottom': 350},
            {'text': '00200W', 'x0': 92, 'x1': 110,
             'top': 5, 'bottom': 10},
            {'text': '00100W', 'x0': 192, 'x1': 210,
             'top': 5, 'bottom': 10},
            {'text': '00000', 'x0': 292, 'x1': 310, 'top': 5,
             'bottom': 10},
        ]
        result = enr618._extract_graticule(FakePage(), words)
        self.assertEqual(
            [item['lat'] for item in result['parallels']], [52.0, 51.0])
        self.assertEqual(
            [item['lon'] for item in result['meridians']],
            [-2.0, -1.0, 0.0])


class TopologyTests(unittest.TestCase):
    def test_region_faces_and_shared_segments(self):
        # Two adjacent squares sharing the edge x=10. The dotted square is
        # closed by a gap that must be closed along the FIR line.
        dotted = LineString([(10, 0), (10, 10), (0, 10), (0, 0), (10, 0)])
        fir = LineString([(10, 0), (20, 0), (20, 10), (10, 10), (10, 0)])
        regions = [('WEST', (5, 5)), ('EAST', (15, 5))]
        result = enr618.build_regions_and_segments(
            dotted=[dotted], fir=[fir], labels=regions,
            close_tolerance=1.0)
        self.assertEqual({r['name'] for r in result['regions']},
                         {'WEST', 'EAST'})
        self.assertEqual(result['gaps'], [])
        shared = [s for s in result['segments'] if len(s['regions']) == 2]
        self.assertEqual(len(shared), 1)
        self.assertEqual(set(shared[0]['regions']), {'WEST', 'EAST'})
        for segment in result['segments']:
            self.assertTrue(segment['regions'])
            self.assertIn(segment['source'], ('dotted', 'fir'))

    def test_unclosed_endpoint_is_reported_as_gap(self):
        dotted = LineString([(0, 0), (10, 0)])
        result = enr618.build_regions_and_segments(
            dotted=[dotted], fir=[], labels=[], close_tolerance=1.0)
        self.assertGreaterEqual(len(result['gaps']), 2)

    def test_connectors_have_connector_source_length_and_regions(self):
        dotted = [
            LineString([(0, 0), (20, 0), (20, 10), (0, 10), (0, 0)]),
            LineString([(10, 0.5), (10, 9.5)]),
        ]
        result = enr618.build_regions_and_segments(
            dotted=dotted, fir=[],
            labels=[('WEST', (5, 5)), ('EAST', (15, 5))],
            close_tolerance=1.0)
        self.assertEqual(result['gaps'], [])
        self.assertEqual(len(result['connectors']), 2)
        self.assertEqual(len(result['connector_info']), 2)
        for info in result['connector_info']:
            self.assertEqual(info['source'], 'connector')
            self.assertAlmostEqual(info['length_px'], 0.7, places=6)
            self.assertEqual(set(info['regions']), {'WEST', 'EAST'})
        connector_segments = [s for s in result['segments']
                              if s['source'] == 'connector']
        self.assertEqual(len(connector_segments), 2)
        for segment in connector_segments:
            self.assertEqual(set(segment['regions']), {'WEST', 'EAST'})
            self.assertAlmostEqual(
                math.hypot(
                    segment['end_xy'][0] - segment['start_xy'][0],
                    segment['end_xy'][1] - segment['start_xy'][1]),
                0.5, places=3)

    def test_outer_edge_uses_fir_path_instead_of_straight_connector(self):
        dotted = [
            LineString([(15, 10), (0, 5), (15, 0)]),
            LineString([(10.4, 5), (15, 5)]),
        ]
        fir = [LineString([(10, -2), (10, 12)])]
        result = enr618.build_regions_and_segments(
            dotted=dotted, fir=fir, labels=[], close_tolerance=1.0)
        self.assertEqual(len(result['fir_edges']), 1)
        self.assertEqual(len(result['fir_edge_info']), 1)
        edge = result['fir_edge_info'][0]
        self.assertEqual(edge['source'], 'fir')
        self.assertAlmostEqual(edge['length_px'], 10 / 3, places=5)
        self.assertEqual(len(result['connectors']), 1)
        self.assertAlmostEqual(result['connectors'][0].length, 0.4,
                               places=6)
        self.assertAlmostEqual(
            result['connector_info'][0]['length_px'], 0.4, places=6)

    def test_fir_path_closes_edge_missing_dots(self):
        # WEST is open on its east side; the FIR path supplies that missing
        # edge and separates WEST from EAST.
        dotted = LineString([(10, 10), (0, 10), (0, 0), (10, 0)])
        fir = LineString([(10, 0), (10, 10), (20, 10), (20, 0), (10, 0)])
        result = enr618.build_regions_and_segments(
            dotted=[dotted], fir=[fir],
            labels=[('WEST', (5, 5)), ('EAST', (15, 5))],
            close_tolerance=1.0)
        self.assertEqual(
            {r['name'] for r in result['regions']}, {'WEST', 'EAST'})
        self.assertTrue(all(r['face'] is not None
                            for r in result['regions']))
        self.assertEqual(result['gaps'], [])
        shared = [s for s in result['segments']
                  if set(s['regions']) == {'WEST', 'EAST'}]
        self.assertEqual(len(shared), 1)
        self.assertEqual(shared[0]['source'], 'fir')

    def test_shared_face_is_gap_not_duplicate_region(self):
        dotted = LineString([(0, 0), (10, 0), (10, 10), (0, 10), (0, 0)])
        cta_tma = LineString([(4, 4), (8, 4), (8, 8), (4, 8), (4, 4)])
        result = enr618.build_regions_and_segments(
            dotted=[dotted], fir=[],
            labels=[('OUTER', (1, 1)), ('INNER', (6, 6))],
            close_tolerance=1.0,
            cta_tma=[('CTA1', cta_tma)])
        by_name = {r['name']: r for r in result['regions']}
        self.assertIsNotNone(by_name['OUTER']['face'])
        self.assertIsNone(by_name['INNER']['face'])
        self.assertEqual(len(result['faces']), 1)
        gap = [g for g in result['gaps']
               if g.get('kind') == 'cta_tma_only_edge']
        self.assertEqual(len(gap), 1)
        self.assertEqual(set(gap[0]['regions']), {'OUTER', 'INNER'})
        self.assertEqual(gap[0]['boundary'], 'CTA1')
        self.assertEqual(result['segments'], [])

    def test_fir_path_separates_duplicate_labels(self):
        dotted = LineString([(0, 0), (10, 0), (10, 10), (0, 10), (0, 0)])
        fir = LineString([(5, 0), (5, 10)])
        result = enr618.build_regions_and_segments(
            dotted=[dotted], fir=[fir],
            labels=[('WEST', (2, 5)), ('EAST', (8, 5))],
            close_tolerance=1.0)
        self.assertTrue(all(r['face'] is not None
                            for r in result['regions']))
        self.assertEqual(result['gaps'], [])
        shared = [s for s in result['segments']
                  if set(s['regions']) == {'WEST', 'EAST'}]
        self.assertEqual(len(shared), 1)
        self.assertEqual(shared[0]['source'], 'fir')

    def test_fir_boundary_crossing_region_does_not_split_it(self):
        dotted = LineString([(0, 0), (10, 0), (10, 10), (0, 10), (0, 0)])
        fir = LineString([(5, 0), (5, 10)])
        result = enr618.build_regions_and_segments(
            dotted=[dotted], fir=[fir], labels=[('WEST', (2, 5))],
            close_tolerance=1.0)
        self.assertEqual(len(result['faces']), 1)
        self.assertEqual(result['faces'][0].area, 100.0)


class ProjectionFailureTests(unittest.TestCase):
    def test_graticule_fit_recovers_tm_parameters(self):
        params = (5.8e-4, -2.3, 320.0, 3900.0)
        graticule = _synthetic_graticule(params)
        fit = enr618.fit_projection(graticule)
        self.assertEqual(fit['graticule_intersections'], 35)
        for fitted, expected in zip(fit['params'], params):
            self.assertAlmostEqual(fitted, expected, places=6)
        self.assertLess(fit['graticule_rms_pt'], 0.001)

    def test_printed_pairs_are_qc_only_not_fit_target(self):
        params = (5.8e-4, -2.3, 320.0, 3900.0)
        graticule = _synthetic_graticule(params)
        fit_without = enr618.fit_projection(graticule)
        bad_pairs = [{
            'lat': 10.0, 'lon': 40.0,
            'lat_text': '100000N', 'lon_text': '0400000E',
            'x': 1.0, 'y': 1.0,
        }]
        fit_with = enr618.fit_projection(
            graticule, pairs=bad_pairs,
            lines=[LineString([(0.0, 0.0), (1.0, 0.0)])])
        self.assertEqual(fit_with['params'], fit_without['params'])
        self.assertEqual(fit_with['graticule_rms_pt'],
                         fit_without['graticule_rms_pt'])
        self.assertGreater(fit_with['median_error_nm'], 10.0)

    def test_graticule_fit_fails_loudly_when_rms_exceeds_threshold(self):
        params = (5.8e-4, -2.3, 320.0, 3900.0)
        graticule = _synthetic_graticule(params, y_shift=(2, 5.0))
        with self.assertRaisesRegex(ValueError,
                                    r'graticule fit failed.*RMS'):
            enr618.fit_projection(graticule)

    def test_point_to_latlon_uses_inverse_only(self):
        params = (5.66602163e-4, -1.98898018, 375.643330,
                  4048.73784)
        lat, lon = 54.0, -3.0
        x, y = enr618.forward_tm(lat, lon, params)
        fit = {'params': params}
        printed = [{'lat': lat, 'lon': lon}]
        got = enr618._point_to_latlon(x, y, fit, printed)
        self.assertAlmostEqual(got[0], lat, places=7)
        self.assertAlmostEqual(got[1], lon, places=7)
        moved = enr618._point_to_latlon(x + 2.0, y, fit, printed)
        back = enr618.inverse_tm(x + 2.0, y, params)
        self.assertAlmostEqual(moved[0], back[0], places=7)
        self.assertAlmostEqual(moved[1], back[1], places=7)
        self.assertNotEqual(moved, [lat, lon])


class ExportFailureTests(unittest.TestCase):
    def _fake_fit(self):
        return {
            'params': (5.66602163e-4, -1.98898018, 375.643330,
                       4048.73784),
            'pixels_per_nm': 1.05,
            'graticule_parallels': 15, 'graticule_meridians': 19,
            'graticule_intersections': 271,
            'graticule_rms_pt': 0.23, 'graticule_max_pt': 1.21,
            'graticule_rms_nm': 0.22, 'graticule_max_nm': 1.15,
            'pairs_paired': 73, 'pairs_matched': 63,
            'median_error_nm': 0.052, 'worst_error_nm': 3.374,
            'median_label_offset_nm': 13.28,
            'worst_label_offset_nm': 18.91,
            'errors': [], 'outliers': [],
        }

    def _square_chart(self, names, extra_words=()):
        dotted, words = [], []
        for index, name in enumerate(names):
            x0 = (index % 5) * 20.0
            y0 = (index // 5) * 20.0
            dotted.append(LineString([
                (x0, y0), (x0 + 10, y0), (x0 + 10, y0 + 10),
                (x0, y0 + 10), (x0, y0)]))
            words.append({
                'text': name, 'size': 10.0,
                'x0': x0 + 4, 'x1': x0 + 6,
                'top': y0 + 4, 'bottom': y0 + 6,
            })
        words.extend(extra_words)
        return {
            'pairs': [{'lat': 54.0, 'lon': -2.0,
                       'lat_text': '540000N', 'lon_text': '0020000W',
                       'x': 1.0, 'y': 1.0}],
            'dotted': [{'line': line, 'points': list(line.coords)}
                       for line in dotted],
            'fir': [],
            'solid_polygons': [],
            'words': words, 'text': '',
            'aero_info_date': '2025-09-05',
        }

    def test_exports_exactly_twenty_regions_without_scottish(self):
        chart = self._square_chart(
            enr618.EXPECTED_REGIONS,
            extra_words=[{'text': 'Scottish', 'size': 5.0,
                          'x0': 6.5, 'x1': 7.5,
                          'top': 6.5, 'bottom': 7.5}])
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(enr618, 'extract_chart',
                                  return_value=chart), \
                mock.patch.object(enr618, 'fit_projection',
                                  return_value=self._fake_fit()):
            data = enr618.export_asr_chart('invented.pdf',
                                           pathlib.Path(tmp) / 'asr.json')
        self.assertEqual(len(data['regions']), 20)
        self.assertEqual(
            {region['name'] for region in data['regions']},
            set(enr618.EXPECTED_REGIONS))
        self.assertNotIn('SCOTTISH',
                         {region['name'] for region in data['regions']})
        self.assertTrue(all(region['points'] for region in data['regions']))
        self.assertEqual(data['gaps'], [])

    def test_scottish_word_is_not_a_region_hint(self):
        names = [name for name in enr618.EXPECTED_REGIONS
                 if name != 'BELFAST']
        chart = self._square_chart(
            names,
            extra_words=[{'text': 'Scottish', 'size': 5.0,
                          'x0': 6.5, 'x1': 7.5,
                          'top': 6.5, 'bottom': 7.5}])
        with mock.patch.object(enr618, 'extract_chart', return_value=chart), \
                mock.patch.object(enr618, 'fit_projection',
                                  return_value=self._fake_fit()):
            with self.assertRaisesRegex(ValueError,
                                        'missing region names: BELFAST'):
                enr618.export_asr_chart('invented.pdf')

    def test_export_lists_connectors_with_nm_length_and_three_nm_flag(self):
        dotted = [
            LineString([(0, 0), (20, 0), (20, 10), (0, 10), (0, 0)]),
            LineString([(10, 0.5), (10, 9.5)]),
        ]
        words = [
            {'text': 'BELFAST', 'size': 10.0,
             'x0': 4, 'x1': 6, 'top': 4, 'bottom': 6},
            {'text': 'CHATHAM', 'size': 10.0,
             'x0': 14, 'x1': 16, 'top': 4, 'bottom': 6},
        ]
        others = [name for name in enr618.EXPECTED_REGIONS
                  if name not in ('BELFAST', 'CHATHAM')]
        for index, name in enumerate(others):
            x0 = 40 + (index % 6) * 10.0
            y0 = (index // 6) * 10.0
            dotted.append(LineString([
                (x0, y0), (x0 + 5, y0), (x0 + 5, y0 + 5),
                (x0, y0 + 5), (x0, y0)]))
            words.append({
                'text': name, 'size': 10.0,
                'x0': x0 + 1.5, 'x1': x0 + 3.5,
                'top': y0 + 1.5, 'bottom': y0 + 3.5,
            })
        chart = {
            'pairs': [{'lat': 54.0, 'lon': -2.0,
                       'lat_text': '540000N', 'lon_text': '0020000W',
                       'x': 1.0, 'y': 1.0}],
            'dotted': [{'name': f'D{i}', 'line': line,
                        'points': list(line.coords)}
                       for i, line in enumerate(dotted)],
            'fir': [],
            'solid_polygons': [],
            'words': words,
            'text': '', 'aero_info_date': '2025-09-05',
        }
        fit = self._fake_fit()
        fit['pixels_per_nm'] = 0.1
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(enr618, 'extract_chart',
                                  return_value=chart), \
                mock.patch.object(enr618, 'fit_projection',
                                  return_value=fit):
            data = enr618.export_asr_chart(
                'invented.pdf', pathlib.Path(tmp) / 'asr.json')
        self.assertEqual(len(data['connectors']), 2)
        for connector in data['connectors']:
            self.assertEqual(connector['source'], 'connector')
            self.assertEqual(set(connector['regions']),
                             {'BELFAST', 'CHATHAM'})
            self.assertAlmostEqual(connector['length_nm'], 7.0, places=3)
            self.assertTrue(connector['over_3_nm'])
            self.assertEqual(connector['flag'], 'longer_than_3_nm')
        connector_segments = [
            s for s in data['segments'] if s['source'] == 'connector']
        self.assertTrue(connector_segments)

    def test_no_dotted_paths_fails_loudly(self):
        chart = {
            'pairs': [{'lat': 54.0, 'lon': -2.0, 'lat_text': '540000N',
                       'lon_text': '0020000W', 'x': 1.0, 'y': 1.0}],
            'dotted': [], 'fir': [], 'words': [],
            'text': '', 'aero_info_date': '2025-09-05',
        }
        with mock.patch.object(enr618, 'extract_chart', return_value=chart), \
                mock.patch.object(enr618, 'fit_projection',
                                  return_value=self._fake_fit()):
            with self.assertRaisesRegex(ValueError, 'no dotted'):
                enr618.export_asr_chart('invented.pdf')

    def test_missing_region_name_fails_loudly(self):
        chart = {
            'pairs': [{'lat': 54.0, 'lon': -2.0, 'lat_text': '540000N',
                       'lon_text': '0020000W', 'x': 1.0, 'y': 1.0}],
            'dotted': [{'line': LineString([(0, 0), (1, 0)]),
                        'points': [(0, 0), (1, 0)]}],
            'fir': [], 'words': [], 'text': '',
            'aero_info_date': '2025-09-05',
        }
        with mock.patch.object(enr618, 'extract_chart', return_value=chart), \
                mock.patch.object(enr618, 'fit_projection',
                                  return_value=self._fake_fit()):
            with self.assertRaisesRegex(ValueError, 'missing region names'):
                enr618.export_asr_chart('invented.pdf')


class OutlierClassificationTests(unittest.TestCase):
    def test_outliers_over_three_nm_are_classified(self):
        params = (5.66602163e-4, -1.98898018, 375.643330,
                  4048.73784)
        p1 = enr618.forward_tm(54.0, -2.0, params)
        p2 = enr618.forward_tm(53.0, -1.0, params)
        pairs = [
            {'lat': 54.0, 'lon': -2.0, 'lat_text': '540000N',
             'lon_text': '0020000W', 'x': 0.0, 'y': 0.0},
            {'lat': 53.0, 'lon': -1.0, 'lat_text': '530000N',
             'lon_text': '0010000W', 'x': 0.0, 'y': 0.0},
        ]
        chart = {
            'pairs': pairs,
            'dotted': [{'name': 'D1', 'line': LineString(
                [(p1[0] - 100, p1[1] - 100),
                 (p1[0] + 100, p1[1] - 100)])}],
            'fir': [{'name': 'F1', 'line': LineString(
                [(p1[0] - 10, p1[1]), (p1[0] + 10, p1[1])])}],
            'solid_lines': [{'name': 'C1', 'line': LineString(
                [(p1[0] - 10, p1[1] + 0.5),
                 (p1[0] + 10, p1[1] + 0.5)])}],
        }
        fit = {
            'params': params,
            'errors': [
                {'lat_text': '540000N', 'lon_text': '0020000W',
                 'error_nm': 5.0, 'error_px': 5.2},
                {'lat_text': '530000N', 'lon_text': '0010000W',
                 'error_nm': 4.0, 'error_px': 4.2},
            ],
        }
        assigned = enr618.classify_outliers(fit, chart, {
            'ambiguous_pairs': [],
        })
        self.assertEqual(len(assigned), 2)
        self.assertEqual(assigned[0]['classification'],
                         'fir_cta_annotation')
        self.assertEqual(assigned[0]['classification_label'],
                         'FIR/CTA annotation')
        self.assertEqual(assigned[1]['classification'],
                         'projection_error')
        mispaired = enr618.classify_outliers(fit, chart, {
            'ambiguous_pairs': [{'lat_text': '540000N',
                                 'candidates': 2}],
        })
        self.assertEqual(mispaired[0]['classification'],
                         'mispaired_label')
        self.assertEqual(mispaired[0]['classification_label'],
                         'mispaired label')
        self.assertEqual(mispaired[0]['pairing_candidates'], 2)
        self.assertTrue(mispaired[0]['boundary_point_moved'])


class FetchTests(unittest.TestCase):
    def test_enr_6_18_looks_like_pdf_and_filenames(self):
        self.assertEqual(fetch.page_filename('ENR-6'), 'EG-ENR-6.html')
        self.assertEqual(fetch.page_filename('ENR-6-18'), 'EG-ENR-6-18.pdf')
        self.assertTrue(fetch.looks_like_page('ENR-6-18', b'%PDF-1.7\n'))
        self.assertFalse(fetch.looks_like_page('ENR-6-18', b'<html>'))
        html = b'<div id="ENR-6"><a href="../../graphics/42.pdf">ENR 6-18</a></div>'
        self.assertTrue(fetch.looks_like_page('ENR-6', html))

    def test_fetch_resolves_chart_link_and_caches_pdf(self):
        index_url = fetch.page_url('ENR-6', '2026-11-26')
        pdf_url = index_url.rsplit('/', 1)[0] + '/../../graphics/42.pdf'
        pdf_url = 'https://www.aurora.nats.co.uk/htmlAIP/Publications/2026-11-26-AIRAC/graphics/42.pdf'
        index = (b'<div id="ENR-6"><a href="../../graphics/42.pdf">'
                 b'ENR 6-18</a></div>')
        requested = []

        def opener(url, timeout=60):
            requested.append(url)
            body = index if url == index_url else b'%PDF-1.7\nchart'
            return type('Response', (), {
                'status': 200,
                'read': lambda self: body,
                'close': lambda self: None,
            })()

        with tempfile.TemporaryDirectory() as tmp:
            result = fetch.fetch_pages(
                ['ENR-6', 'ENR-6-18'], eaip_date='2026-11-26',
                cache_root=tmp, opener=opener, sleep=lambda _: None,
                delay=0)
            self.assertEqual(result['failed'], [])
            self.assertEqual(requested, [index_url, pdf_url])
            self.assertEqual(
                fetch.read_cached_page(tmp, '2026-11-26', 'ENR-6-18'),
                b'%PDF-1.7\nchart')
            manifest = json.loads((pathlib.Path(tmp) / '2026-11-26' /
                                   'manifest.json').read_text())
            self.assertEqual(manifest['pages']['ENR-6-18']['url'], pdf_url)
            self.assertTrue(
                (pathlib.Path(tmp) / '2026-11-26' /
                 'EG-ENR-6-18.pdf').is_file())

    def test_cached_chart_keeps_resolved_pdf_url_in_manifest(self):
        index_url = fetch.page_url('ENR-6', '2026-11-26')
        pdf_url = index_url.rsplit('/', 1)[0] + '/../../graphics/42.pdf'
        pdf_url = ('https://www.aurora.nats.co.uk/htmlAIP/Publications/'
                   '2026-11-26-AIRAC/graphics/42.pdf')
        index = (b'<div id="ENR-6"><a href="../../graphics/42.pdf">'
                 b'ENR 6-18</a></div>')

        def opener(url, timeout=60):
            body = index if url == index_url else b'%PDF-1.7\nchart'
            return type('Response', (), {
                'status': 200,
                'read': lambda self: body,
                'close': lambda self: None,
            })()

        with tempfile.TemporaryDirectory() as tmp:
            fetch.fetch_pages(
                ['ENR-6', 'ENR-6-18'], eaip_date='2026-11-26',
                cache_root=tmp, opener=opener, sleep=lambda _: None,
                delay=0)
            # A second run is all cache hits: it must not replace the chart's
            # resolved PDF URL in the manifest with the ENR 6 index URL.
            called = []

            def fail_opener(url, timeout=60):
                called.append(url)
                raise AssertionError('unexpected request')

            result = fetch.fetch_pages(
                ['ENR-6', 'ENR-6-18'], eaip_date='2026-11-26',
                cache_root=tmp, opener=fail_opener, sleep=lambda _: None,
                delay=0)
            self.assertEqual(result['failed'], [])
            self.assertEqual(called, [])
            run_urls = {entry['page']: entry['url']
                        for entry in result['cached']}
            self.assertEqual(run_urls['ENR-6-18'], pdf_url)
            manifest = json.loads((pathlib.Path(tmp) / '2026-11-26' /
                                   'manifest.json').read_text())
            self.assertEqual(manifest['pages']['ENR-6-18']['url'], pdf_url)

    def test_fetch_requires_index_for_chart(self):
        def opener(url, timeout=60):
            return type('Response', (), {
                'status': 200,
                'read': lambda self: b'<div id="ENR-6"></div>',
                'close': lambda self: None,
            })()

        with tempfile.TemporaryDirectory() as tmp:
            result = fetch.fetch_pages(
                ['ENR-6-18'], eaip_date='2026-11-26', cache_root=tmp,
                opener=opener, sleep=lambda _: None, delay=0)
            self.assertTrue(result['failed'] or result['not_attempted'])


if __name__ == '__main__':
    unittest.main()

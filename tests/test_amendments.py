import datetime
import unittest
from unittest import mock

from bs4 import BeautifulSoup

import eaip
from eaip.amendments import remove_noncurrent_amendments
from eaip.enr21 import parse_enr21
from eaip.enr41 import parse_enr41
from eaip.enr51 import parse_enr51
from eaip.fetch import parse_menu_icaos


DELETED = 'AmdtDeletedAIRAC'
INSERTED = 'AmdtInsertedAIRAC'
EAIP_DATE = datetime.datetime(2026, 1, 22)


def soup(html):
    return BeautifulSoup(html, 'html.parser')


class TestRemoveNoncurrentAmendments(unittest.TestCase):
    """Synthetic markup using the classes seen in the live eAIP pages."""

    def clean(self, html):
        return remove_noncurrent_amendments(soup(html))

    def test_deleted_inline_text_is_removed_and_inserted_text_kept(self):
        cleaned = self.clean(
            '<p>Start '
            '<del class=" AmdtDeletedAIRAC">old</del>'
            '<ins class=" AmdtInsertedAIRAC">current</ins>'
            ' end</p>')
        self.assertEqual(cleaned.get_text(' ', strip=True), 'Start current end')
        self.assertNotIn('old', cleaned.get_text())
        self.assertIsNone(cleaned.find(class_=INSERTED))

    def test_deleted_table_row_is_removed(self):
        cleaned = self.clean(
            '<table>'
            '<tr class=" AmdtDeletedAIRAC"><td>gone</td></tr>'
            '<tr><td>kept</td></tr>'
            '</table>')
        self.assertEqual(
            [row.get_text(' ', strip=True) for row in cleaned.find_all('tr')],
            ['kept'])

    def test_deleted_block_is_removed_and_inserted_block_is_kept(self):
        cleaned = self.clean(
            '<div class=" AmdtDeletedAIRAC"><p>gone</p></div>'
            '<div class="Note AmdtInsertedAIRAC"><p>kept</p></div>')
        self.assertEqual(cleaned.get_text(' ', strip=True), 'kept')
        self.assertIsNone(cleaned.find(class_=DELETED))
        self.assertIsNone(cleaned.find(class_=INSERTED))

    def test_inserted_table_row_keeps_its_row_structure(self):
        cleaned = self.clean(
            '<table><tr class=" AmdtInsertedAIRAC">'
            '<td>current</td></tr></table>')
        rows = cleaned.find_all('tr')
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].get_text(' ', strip=True), 'current')


class TestEnr21AmendmentMarkup(unittest.TestCase):

    HTML = """<html><body><table>
    <tr row_id="old" class=" AmdtDeletedAIRAC">
      <td>OLD CTA Upper limit: FL 100 Lower limit: SFC Class: C</td>
    </tr>
    <tr row_id="1">
      <td><span class="SD">TEST CTA</span>
        <span class="sdParams">TAIRSPACE;TXT_NAME;1</span>
        571519N<del class=" AmdtDeletedAIRAC">570015N</del> <ins class=" AmdtInsertedAIRAC">0023327W</ins> <del class=" AmdtDeletedAIRAC">0025056W</del>
        Upper limit: FL 100
        Lower limit: SFC
        Class: C</td>
    </tr>
    </table></body></html>"""

    def test_boundary_uses_inserted_text_only(self):
        records = parse_enr21(self.HTML)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]['name'], 'TEST CTA')
        self.assertEqual(records[0]['boundary_text'], '571519N 0023327W')
        self.assertNotIn('570015N', records[0]['boundary_text'])
        self.assertNotIn('0025056W', records[0]['boundary_text'])


def _enr41_row(row_id, ident, name, coord, classes=''):
    return (
        f'<tr id="{row_id}" class="{classes}"><td>'
        f'<strong><span class="SD">{name}</span>'
        '<span class="sdParams">TDME;TXT_NAME;1</span></strong>'
        '\n<p class="line">DME</p></td>'
        f'<td><span class="SD">{ident}</span>'
        '<span class="sdParams">TDME;CODE_ID;1</span></td>'
        f'<td></td><td></td><td>{coord}</td><td></td><td></td><td></td></tr>')


class TestEnr41AmendmentMarkup(unittest.TestCase):

    HTML = (
        '<html><body><table>'
        + _enr41_row('NAV-DME-OLD', 'OLD', 'OLD NAME',
                     '510000.00N 0000000.00W',
                     ' AmdtDeletedAIRAC')
        + _enr41_row(
            'NAV-DME-XXX', 'XXX', 'CURRENT NAME',
            '510000.00N <del class=" AmdtDeletedAIRAC">0000000.00W</del>'
            '<ins class=" AmdtInsertedAIRAC">0000000.00E</ins>')
        + '</table></body></html>')

    def test_deleted_row_and_deleted_longitude_are_not_parsed(self):
        records = parse_enr41(self.HTML)
        self.assertEqual([record['id'] for record in records], ['XXX'])
        self.assertEqual(records[0]['location']['text'],
                         '510000.00N 0000000.00E')
        self.assertEqual(records[0]['location']['lat'], 51.0)
        self.assertEqual(records[0]['location']['lng'], 0.0)


class TestEnr51AmendmentMarkup(unittest.TestCase):

    HTML = """<html><body><table>
    <tr row_id="old" class=" AmdtDeletedAIRAC">
      <td><span class="SD">EGD001</span>
        <span class="sdParams">TAIRSPACE;CODE_ID;1</span>
        <span class="SD">OLD AREA</span>
        <span class="sdParams">TAIRSPACE;TXT_NAME;1</span>
        500000N 0000000W</td>
      <td><p>Upper limit: 1000 FT ALT</p><p>Lower limit: SFC</p></td>
      <td>-</td>
    </tr>
    <tr row_id="2">
      <td><span class="SD">EGD999</span>
        <span class="sdParams">TAIRSPACE;CODE_ID;1</span>
        <span class="SD">TEST AREA</span>
        <span class="sdParams">TAIRSPACE;TXT_NAME;1</span>
        510000N 0000000W <del class=" AmdtDeletedAIRAC">520000N</del>
        <ins class=" AmdtInsertedAIRAC">510001N</ins></td>
      <td><p>Upper limit: 1000 FT ALT</p><p>Lower limit: SFC</p></td>
      <td>-</td>
    </tr>
    </table></body></html>"""

    def test_deleted_row_and_coordinate_are_not_parsed(self):
        records = parse_enr51(self.HTML)
        self.assertEqual([record['ident'] for record in records], ['EGD999'])
        self.assertEqual(records[0]['name'], 'TEST AREA')
        self.assertEqual(records[0]['boundary_text'],
                         '510000N 0000000W 510001N')


class TestAd2AmendmentMarkup(unittest.TestCase):

    HTML = """<html><body><div id="AD-2.EGZZ">
    <div id="EGZZ-AD-2.17">
      <h4 class="Title"><span class="Numbering">EGZZ AD 2.17</span>
        AIR TRAFFIC SERVICES AIRSPACE</h4>
      <table>
        <tr class=" AmdtDeletedAIRAC"><td>OLD ATZ</td><td>old</td></tr>
        <tr class=" AmdtInsertedAIRAC"><td>NEW ATZ</td><td>new</td></tr>
        <tr><td>KEEP ATZ</td><td>keep</td></tr>
      </table>
    </div>
    </div></body></html>"""

    def test_deleted_row_is_removed_and_inserted_row_is_kept(self):
        airfield = eaip.get_airfield_from_raw_html(self.HTML, EAIP_DATE)
        self.assertEqual(airfield.data['2.17']['data'], [
            ['NEW ATZ', 'new'],
            ['KEEP ATZ', 'keep'],
        ])


MENU_HTML = """<html><body><div id="AD-2details">
<div class="Hx AmdtDeletedAIRAC"><a id="EGXXplus" href="EG-AD-2.EGXX-en-GB.html">EGXX</a></div>
<div class="Hx AmdtInsertedAIRAC"><a id="EGKRplus" href="EG-AD-2.EGKR-en-GB.html">EGKR</a></div>
<div class="Hx"><a id="EGLLplus" href="EG-AD-2.EGLL-en-GB.html">EGLL</a></div>
</div></body></html>"""


class _FakeResponse:

    def __init__(self, html):
        self.html = html

    async def text(self):
        return self.html

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False


class _FakeSession:

    def __init__(self, html):
        self.html = html

    def get(self, url):
        return _FakeResponse(self.html)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False


class TestMenuAmendmentMarkup(unittest.IsolatedAsyncioTestCase):

    def test_fetch_menu_parser_ignores_deleted_icao(self):
        self.assertEqual(parse_menu_icaos(MENU_HTML), ['EGKR', 'EGLL'])

    async def test_airfield_menu_parser_ignores_deleted_icao(self):
        with mock.patch.object(
                eaip.aiohttp, 'ClientSession',
                side_effect=lambda: _FakeSession(MENU_HTML)):
            icaos = await eaip.get_airfields_icao(EAIP_DATE)
        self.assertEqual(icaos, ['EGKR', 'EGLL'])


if __name__ == '__main__':
    unittest.main()

from copy import deepcopy
from datetime import date
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import time
import unittest
from urllib.parse import parse_qs, urlsplit

from rebuild.core.encoding import digest
from rebuild.listings.range_dou import _Page, _reader, _read_section
from rebuild.listings.range_dou_pages import _acquire, _observation, _plan, _verify_page
from rebuild.transport.http import Response
from rebuild.listings.test_range_dou import DAY, READER, ROUTES, listing, publication


URL = READER + '?data=14-03-2026&secao=do3'
CAPTURE = (Path(__file__).resolve().parents[2] / 'docs/verification/dentro-rebuild/evidence'
           / 'c41-event-route/diary-opening.bin')


def source():
    flags = {'DO1E': False}
    routes = ROUTES.split('<script id="params"', 1)[0]
    raw = (routes + listing('DO3', flags, [publication('DO3', 'edital-1234', '77'),
                                           publication('DO3', 'edital-5678', '77')])).encode()
    response = Response(URL, raw, 200, {'content-type': 'text/html'})
    reader = _reader(_Page(raw), URL, ())
    _, _, rows = _read_section(reader, DAY, 'DO3', URL, None, lambda *_args, **_kwargs: response)
    return raw, {'publications': rows, 'requests': [
        {'url': URL, 'method': 'GET', 'status': 200, 'sha256': digest(raw)}]}


class RangeDouPageTests(unittest.TestCase):
    def test_same_printed_page_groups_two_known_ids_without_matching_an_unknown_id(self):
        raw, payload = source()
        with TemporaryDirectory() as work:
            directory = Path(work)
            (directory / digest(raw)).write_bytes(raw)
            groups, gaps = _plan(payload, DAY, ['1234', '5678', '9999'], directory)
        self.assertEqual(groups, {(77, 4): [(row, digest(raw)) for row in payload['publications']]})
        self.assertEqual([row['publication_id'] for row in gaps], ['9999'])

    def test_refuses_unsupported_sections_missing_pages_and_changed_listing_fields(self):
        raw, payload = source()
        for changes in ({'section': 'DO2'}, {'locator': {'edition_number': '77-A', 'page': '4'}},
                        {'locator': {'edition_number': '77'}}, {'title': 'Different edital'},
                        {'title': 'x' * 501},
                        {'locator': {'edition_number': '77', 'page': '5'}}):
            altered = deepcopy(payload)
            altered['publications'][0].update(changes)
            with self.subTest(changes=changes), TemporaryDirectory() as work:
                directory = Path(work)
                (directory / digest(raw)).write_bytes(raw)
                groups, gaps = _plan(altered, DAY, ['1234'], directory)
                self.assertEqual(groups, {})
                self.assertEqual([row['publication_id'] for row in gaps], ['1234'])

    def test_refuses_changed_listing_bytes_and_ambiguous_successful_receipt(self):
        raw, payload = source()
        with TemporaryDirectory() as work:
            directory = Path(work)
            (directory / digest(raw)).write_bytes(raw + b'changed')
            self.assertIn('bytes differ', _plan(payload, DAY, ['1234'], directory)[1][0]['reason'])
            payload['requests'].append({**payload['requests'][0], 'sha256': digest(b'other')})
            self.assertIn('one successful body digest', _plan(payload, DAY, ['1234'], directory)[1][0]['reason'])

    def test_requires_exact_printed_section_issue_date_and_page_code(self):
        text = ('Seção 3     ISSN 1677-7069     Nº 77, sábado, 14 de março de 2026\n'
                'official content\nhttp://www.in.gov.br/autenticidade.html, pelo código 05302026031400004')
        _verify_page(text, DAY, 77, 4)
        for incorrect in ('Seção 2', 'Nº 770', '15 de março', '05302026031400005'):
            original = {'Seção 2': 'Seção 3', 'Nº 770': 'Nº 77', '15 de março': '14 de março',
                        '05302026031400005': '05302026031400004'}[incorrect]
            with self.subTest(incorrect=incorrect), self.assertRaisesRegex(ValueError, 'exact issue'):
                _verify_page(text.replace(original, incorrect), DAY, 77, 4)

    def test_the_section_cover_names_the_issue_after_the_year_and_city(self):
        text = ('   \n\n\nISSN 1677-7069\nREPÚBLICA FEDERATIVA DO BRASIL • IMPRENSA NACIONAL\n'
                'Ano CLXIV Nº 77 Brasília - DF, sábado, 14 de março de 2026 3\nSumário\n'
                'http://www.in.gov.br/autenticidade.html, pelo código 05302026031400001')
        _verify_page(text, DAY, 77, 1)
        for edition, page, changed in ((77, 4, text.replace('00001', '00004')), (78, 1, text),
                                       (77, 1, text.replace('14 de março', '15 de março'))):
            with self.subTest(edition=edition, page=page), self.assertRaisesRegex(ValueError, 'exact issue'):
                _verify_page(changed, DAY, edition, page)

    def test_title_evidence_preserves_ambiguity_and_missing_titles(self):
        raw, payload = source()
        row = payload['publications'][0]
        self.assertEqual([_observation(row, digest(raw), text)['title_match'] for text in
                          ('edital nº 10', 'edital nº 1', 'edital nº 1 edital nº 1')],
                         ['missing', 'unique', 'ambiguous'])

    @unittest.skipUnless(shutil.which('pdftotext'), 'Existing Poppler runtime required')
    def test_extracts_retained_real_section_three_page_and_checks_exact_receipt(self):
        day, raw = date(2024, 10, 11), CAPTURE.read_bytes()
        expected = {'data': ['11/10/2024'], 'jornal': ['530'], 'pagina': ['149'],
                    'captchafield': ['firstAccess']}

        def transport(url, allowed, _deadline, *, max_bytes):
            self.assertEqual((allowed, parse_qs(urlsplit(url).query)), ([url], expected))
            self.assertLessEqual(len(raw), max_bytes)
            return {'raw': raw, 'url': url, 'requested_url': url, 'hops': [{'url': url, 'status': 200}],
                    'content_type': 'application/pdf', 'sha256': digest(raw)}

        with TemporaryDirectory() as work:
            directory = Path(work)
            attachment, text = _acquire(day, 198, 149, directory, time.monotonic() + 15, transport)
            self.assertTrue((directory / attachment['body_sha256']).is_file())
            self.assertIn('edital nº 1 - trf da 6ª regiao', text)
            with self.assertRaisesRegex(ValueError, 'exact issue'):
                _acquire(day, 199, 149, directory, time.monotonic() + 15, transport)
            with self.assertRaisesRegex(ValueError, 'direct'):
                _acquire(day, 198, 149, directory, time.monotonic() + 15,
                         lambda *args, **options: transport(*args, **options) | {'hops': []})


if __name__ == '__main__':
    unittest.main()

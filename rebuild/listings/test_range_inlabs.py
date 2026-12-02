from datetime import date, datetime, timezone
import io
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import skipUnless
import zipfile

import psycopg

from rebuild.core.encoding import digest
from rebuild.listings import range_inlabs as inlabs
from rebuild.transport.http import Response, SourceFailure

DAY = date(2026, 11, 25)
ACCOUNT = ('dentro@example.org', 'not-a-real-password')


def article(id_materia, page, heading, text, *, art_type='Edital', edition='221', pub_date='25/11/2026',
            section='DO3'):
    """An act shaped like the INLABS XML read on 2026-11-30 (attribute names from its data dictionary)."""
    return (f'<xml><article id="5234{page}" name="x" idOficio="1" pubName="{section}" artType="{art_type}" '
            f'pubDate="{pub_date}" artClass="00001" artCategory="Ministério da Ciência/FINEP" artSize="12" '
            f'artNotes="" numberPage="{page}" pdfPage="http://pesquisa.in.gov.br/x" editionNumber="{edition}" '
            f'highlightType="" highlightPriority="" highlight="" highlightImage="" highlightImageName="" '
            f'idMateria="{id_materia}"><body><Identifica><![CDATA[{heading}]]></Identifica><Data></Data>'
            f'<Ementa></Ementa><Titulo></Titulo><SubTitulo></SubTitulo><Texto><![CDATA[{text}]]></Texto>'
            f'</body><Midias></Midias></article></xml>').encode()


def section_zip(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


DO3 = section_zip({
    '530_20261125_2.xml': article('2', 130, '', '<p>segunda parte do edital</p>'),
    '530_20261125_1.xml': article('2', 128, 'EDITAL Nº 1/2026', '<p class="identifica">EDITAL Nº 1/2026</p>'
                                                                 '<p>Chamada p&uacute;blica de fomento.</p>'),
    '530_20261125_3.xml': article('3', 21, 'EXTRATO DE CONTRATO', '<p>Extrato.</p>', art_type='Extrato'),
    '530_20261125_4.xml': article('4', '', 'SEM PÁGINA', '<p>x</p>'),
    '3_FINEP_25_001.jpg': b'\xff\xd8 image',
})


class Fake:
    """INLABS's HTTP answers, at the transport boundary."""

    def __init__(self, folders, files, *, cookie=True):
        self.folders, self.files, self.cookie, self.calls = folders, files, cookie, []

    def __call__(self, url, method, body, headers, limit, deadline, *, contexts, session_cookie=None):
        self.calls.append((method, url))
        if url.endswith('logar.php'):
            assert headers['origem'] == '736372697074' and b'password=' in body
            return Response(url, b'', 302, {'set-cookie': 'inlabs_session_cookie=abc; path=/'} if self.cookie else {})
        assert headers['cookie'] == 'inlabs_session_cookie=abc'
        query = url.split('?', 1)[1]
        if '&dl=' not in query:
            day = query.split('p=', 1)[1]
            names = ''.join(f'<a href="?p={day}&dl={n}">{n}</a>' for n in self.folders.get(day, ()))
            return Response(url, names.encode(), 200, {})
        name = query.split('dl=', 1)[1]
        raw = self.files.get(name)
        if isinstance(raw, Exception):
            raise raw
        return Response(url, raw if raw is not None else b'<html>Arquivo n\xc3\xa3o encontrado</html>', 200, {})


class Parsing(unittest.TestCase):
    def test_parts_of_one_act_are_joined_in_page_order(self):
        acts, unparsed = inlabs.parse(DO3, DAY, 'DO3')
        edital = next(act for act in acts if act.id_materia == '2')
        self.assertEqual(edital.pages, (128, 130))
        self.assertEqual(edital.heading, 'EDITAL Nº 1/2026')
        self.assertEqual(edital.text, 'EDITAL Nº 1/2026\nChamada pública de fomento.\nsegunda parte do edital')
        self.assertEqual([part['page'] for part in edital.parts], [128, 130])
        self.assertEqual(edital.parts[0]['sha256'], digest(article('2', 128, 'EDITAL Nº 1/2026',
                         '<p class="identifica">EDITAL Nº 1/2026</p><p>Chamada p&uacute;blica de fomento.</p>')))
        self.assertEqual(sorted(act.id_materia for act in acts), ['2', '3'])

    def test_a_malformed_act_is_kept_as_unparsed_not_dropped(self):
        _, unparsed = inlabs.parse(DO3, DAY, 'DO3')
        self.assertEqual([item['file'] for item in unparsed], ['530_20261125_4.xml'])

    def test_an_act_from_another_day_is_unparsed(self):
        raw = section_zip({'a.xml': article('9', 1, 'X', '<p>x</p>', pub_date='24/11/2026')})
        acts, unparsed = inlabs.parse(raw, DAY, 'DO3')
        self.assertEqual((acts, len(unparsed)), ([], 1))


class Schedule(unittest.TestCase):
    def test_today_is_read_only_after_ten_in_brasilia(self):
        morning = datetime(2026, 11, 30, 12, 59, tzinfo=timezone.utc)  # 09:59 in Brasília
        later = datetime(2026, 11, 30, 13, 1, tzinfo=timezone.utc)
        self.assertEqual(inlabs.due_days(morning, {}, 2), [date(2026, 11, 29), date(2026, 11, 28)])
        self.assertEqual(inlabs.due_days(later, {}, 2), [date(2026, 11, 30), date(2026, 11, 29)])

    def test_complete_days_are_skipped(self):
        later = datetime(2026, 11, 30, 13, 1, tzinfo=timezone.utc)
        self.assertEqual(inlabs.due_days(later, {date(2026, 11, 29): 'complete'}, 3),
                         [date(2026, 11, 30), date(2026, 11, 28)])


class Access(unittest.TestCase):
    def test_login_without_a_session_cookie_fails(self):
        with self.assertRaises(inlabs.LoginFailed):
            inlabs.Session(ACCOUNT, send=Fake({}, {}, cookie=False))

    def test_folder_lists_only_that_days_sections(self):
        session = inlabs.Session(ACCOUNT, send=Fake({'2026-11-25': ['2026-11-25-DO3.zip', '2026-11-25-DO2E.zip',
                                                                    '2026-11-24-DO1.zip']}, {}))
        self.assertEqual(session.folder(DAY), ['DO3', 'DO2E'])

    def test_a_page_instead_of_a_zip_is_a_source_failure(self):
        session = inlabs.Session(ACCOUNT, send=Fake({}, {}))
        with self.assertRaisesRegex(SourceFailure, 'not a ZIP'):
            session.section(DAY, 'DO1E')

    def test_credentials_file_needs_two_lines(self):
        with TemporaryDirectory() as folder:
            path = Path(folder, 'inlabs')
            path.write_text('only-one-line\n')
            with self.assertRaises(inlabs.LoginFailed):
                inlabs.credentials(path)


@skipUnless(os.getenv('DENTRO_TEST_INLABS_DSN'), 'Isolated PostgreSQL required')
class Store(unittest.TestCase):
    def setUp(self):
        self.db = psycopg.connect(os.environ['DENTRO_TEST_INLABS_DSN'], autocommit=True)
        self.db.execute('DELETE FROM public.dentro_iaia_daily_edition_intake')
        self.db.execute("DELETE FROM public.dentro_iaia_date_range_checkpoint WHERE root_id='federal-inlabs-listing'")
        for table in ('act', 'section', 'day'):
            self.db.execute(f'DELETE FROM public.dentro_iaia_inlabs_{table}')
        self.folder = TemporaryDirectory()
        self.bodies = Path(self.folder.name)
        self.now = datetime(2026, 11, 26, 14, 0, tzinfo=timezone.utc)  # 11:00 in Brasília on 2026-11-26

    def tearDown(self):
        self.db.close()
        self.folder.cleanup()

    def run_with(self, fake):
        return inlabs.run_once(self.db, ACCOUNT, self.bodies, 2, now=self.now, send=fake, pause=0)

    def test_a_day_is_stored_once_with_its_acts_and_texts(self):
        fake = Fake({'2026-11-25': ['2026-11-25-DO3.zip']}, {'2026-11-25-DO3.zip': DO3})
        result = self.run_with(fake)
        self.assertEqual(result['days'][0], {'day': '2026-11-26', 'state': 'awaiting'})
        self.assertEqual(result['days'][1], {'day': '2026-11-25', 'state': 'complete', 'sections': {'DO3': 'stored'}})
        self.assertEqual(result['listings'], {'2026-11-25': 2})
        row = self.db.execute('''SELECT state, act_count, zip_digest, jsonb_array_length(unparsed)
            FROM public.dentro_iaia_inlabs_section WHERE publication_day=%s''', (DAY,)).fetchone()
        self.assertEqual(row, ('stored', 2, digest(DO3), 1))
        self.assertEqual((self.bodies / digest(DO3)).read_bytes(), DO3)
        pages, text_digest = self.db.execute('''SELECT pages, text_digest FROM public.dentro_iaia_inlabs_act
            WHERE publication_day=%s AND id_materia='2' ''', (DAY,)).fetchone()
        self.assertEqual(pages, [128, 130])
        self.assertTrue((self.bodies / text_digest).read_text().startswith('EDITAL Nº 1/2026'))
        downloads = [url for method, url in fake.calls if '&dl=' in url]
        self.run_with(fake)
        self.assertEqual([url for method, url in fake.calls if '&dl=' in url], downloads)

    def test_a_failed_section_is_retried_and_then_stored(self):
        fake = Fake({'2026-11-25': ['2026-11-25-DO3.zip']},
                    {'2026-11-25-DO3.zip': SourceFailure('transport_TimeoutError')})
        result = self.run_with(fake)
        self.assertEqual(result['days'][1]['sections'], {'DO3': 'failed'})
        state, reason = self.db.execute('''SELECT state, reason FROM public.dentro_iaia_inlabs_section
            WHERE publication_day=%s''', (DAY,)).fetchone()
        self.assertEqual((state, reason), ('failed', 'SourceFailure: transport_TimeoutError'))
        self.assertEqual(self.db.execute('SELECT state FROM public.dentro_iaia_inlabs_day WHERE publication_day=%s',
                                         (DAY,)).fetchone()[0], 'incomplete')
        fake.files['2026-11-25-DO3.zip'] = DO3
        self.assertEqual(self.run_with(fake)['days'][1]['sections'], {'DO3': 'stored'})

    def test_today_stays_incomplete_for_late_extra_editions(self):
        fake = Fake({'2026-11-26': ['2026-11-26-DO3.zip']},
                    {'2026-11-26-DO3.zip': section_zip({'a.xml': article('7', 3, 'X', '<p>x</p>',
                                                                         pub_date='26/11/2026')})})
        result = self.run_with(fake)
        self.assertEqual(result['days'][0]['state'], 'incomplete')


if __name__ == '__main__':
    unittest.main()
